// SPDX-License-Identifier: GPL-2.0
/* Step 8.3c-1. Root-only, exclusive, fixed D128 transport; no Linux RAM DMA.
 * no-map DDR is mapped as Device memory, accessed ONLY through aligned readl/writel.
 * No userspace mmap, no cacheable aliases, no global cache-flush commands.
 */
#include <linux/module.h>
#include <linux/platform_device.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/of_reserved_mem.h>
#include <linux/io.h>
#include <linux/mm.h>
#include <linux/miscdevice.h>
#include <linux/fs.h>
#include <linux/uaccess.h>
#include <linux/clk.h>
#include <linux/gpio/consumer.h>
#include <linux/delay.h>
#include <linux/mutex.h>
#include <linux/jiffies.h>
#include <linux/firmware/xlnx-zynqmp.h>

#define DDR_BASE 0x20000000ULL
#define DDR_SIZE 0x40000000ULL
#define CSR_BASE 0xa0000000ULL
#define IMAGE_HASH 0xc91f5dd6U
#define OPT_BUILD_ID 0xb183d201U
#define OPT_MAX_CLOCK 100000000U /* generated fallback package lowers this ceiling */
static bool optimized;
static bool streaming;
static unsigned int clock_hz = 50000000;
module_param(optimized, bool, 0444);
module_param(streaming, bool, 0444);
module_param(clock_hz, uint, 0444);
MODULE_PARM_DESC(optimized, "Dual HP/four-read profile, fixed B183D201 identity");
MODULE_PARM_DESC(clock_hz, "Validated 50/75/100MHz request; never exceeds routed profile");
struct regop { u32 offset, value; };
#define REG_READ _IOWR('O', 1, struct regop)
#define REG_WRITE _IOW('O', 2, struct regop)
#define META_READ _IOWR('O', 3, struct regop)
/* Step8.4c: four fixed slots; each lease authorizes ONLY its selected slot.
 * Pool: four WG=1 expert slots, program 0x02800000, new output 0x03000000.
 * Program/output memory can never be changed through this exception. */
#define STREAM_MB 0x01000000UL
#define STREAM_SLOT 0x02000000UL
#define STREAM_BYTES 1691648U
#define STREAM_STRIDE 1712128U /* ExpertFormat(2048,512,128,"fp4",grp=1) */
#define STREAM_SLOTS 4U
#define STREAM_MAGIC 0x4d4f4531U
struct streamop { u32 session, run, request, layer, expert, generation, bytes, flag_offset; };
struct streamop_v2 { struct streamop op; u32 slot_index; };
#define STREAM_ARM _IOW('O', 4, struct streamop)
#define STREAM_COMMIT _IOW('O', 5, struct streamop)
#define STREAM_ARM_V2 _IOW('O', 4, struct streamop_v2)
#define STREAM_COMMIT_V2 _IOW('O', 5, struct streamop_v2)
#define STREAM_END _IO('O', 6)
struct lab {
    void __iomem *ddr, *csr, *afi, *afi1, *afi_fs;
    struct clk *clock;
    struct gpio_desc *reset;
    struct miscdevice misc;
    atomic_t owner;
    struct mutex lock;
    bool armed, committed;
    struct streamop stream;
    u32 slot_index;
    size_t filled;
    unsigned long expires;
};

static bool quiet(struct lab *l)
{
    u32 status = readl(l->csr + 12);
    /* CTRL=0 holds the sequencer in reset (HALTED=0). Then WR_IDLE alone is
     * the upstream stop/drain contract. With RUN still set, HALTED is required. */
    return (status & 8) && !(status & 0x316) && (!(status & 128) || (status & 1)) &&
        (!optimized || (readl(l->csr + 0x3f0) & 0xffff0303U) == 0x4d320003U);
}
static bool identity(struct lab *l)
{
    return readl(l->csr) == 0x4f545055 && readl(l->csr + 60) == 5 &&
           readl(l->csr + 72) == (optimized ? OPT_BUILD_ID : 0xb183b001U) && readl(l->csr + 156) == IMAGE_HASH;
}
static int lab_open(struct inode *ino, struct file *f)
{
    struct lab *l = container_of(f->private_data, struct lab, misc);
    if (atomic_cmpxchg(&l->owner, 0, 1)) return -EBUSY;
    f->private_data = l;
    return 0;
}
static int lab_close(struct inode *ino, struct file *f)
{
    struct lab *l = f->private_data;
    unsigned int i;
    /* Stop and drain, never rewrite DDR during failure recovery. */
    writel(0, l->csr + 8);
    for (i = 0; i < 1000 && !quiet(l); i++) usleep_range(1000, 2000);
    if (!quiet(l)) pr_err("otpu_linux: close did not drain bridge; no further memory writes\n");
    l->armed = false;
    atomic_set(&l->owner, 0);
    return 0;
}
static loff_t lab_seek(struct file *f, loff_t off, int whence)
{
    return fixed_size_llseek(f, off, whence, DDR_SIZE);
}
static unsigned long physical_offset(unsigned long logical)
{
    return ((logical >> 6) & 1) * 0x20000000UL + (logical >> 7) * 64 + (logical & 63);
}
static bool stream_live(struct lab *l)
{
    u32 st = readl(l->csr + 12);
    return streaming && optimized && l->armed && time_before(jiffies, l->expires) &&
        (st & 128) && !(st & 0x317) && identity(l);
}
static bool stream_request(struct lab *l)
{
    u32 expected[] = { STREAM_MAGIC, l->stream.session, l->stream.run,
        l->stream.request, l->stream.layer, l->stream.expert, l->slot_index,
        l->stream.generation, l->stream.bytes, 1 };
    unsigned int i;
    for (i = 0; i < ARRAY_SIZE(expected); i++)
        if (readl(l->ddr + physical_offset(STREAM_MB + 4 * i)) != expected[i]) return false;
    rmb();
    return true;
}
static ssize_t transfer_locked(struct file *f, char __user *buffer, size_t count, loff_t *pos, bool writing)
{
    struct lab *l = f->private_data;
    u32 words[256];
    size_t done = 0, n, i;
    bool live;
    if (*pos < 0 || (*pos & 3) || (count & 3) || *pos > DDR_SIZE || count > DDR_SIZE - *pos)
        return -EINVAL;
    if (!identity(l)) return -EBUSY;
    live = !quiet(l);
    if (live) {
        if (!stream_live(l)) return -EBUSY;
        if (writing) {
            if (l->committed) return -EALREADY;
            if (*pos != STREAM_SLOT + l->slot_index * STREAM_STRIDE + l->filled ||
                count > l->stream.bytes - l->filled)
                return -EPERM;
            if (!stream_request(l)) return -ESTALE;
        } else if (*pos < STREAM_MB || *pos > STREAM_MB + 256 || count > STREAM_MB + 256 - *pos)
            return -EPERM;
    }
    while (done < count) {
        if (live && !stream_live(l)) return -EBUSY;
        n = min_t(size_t, sizeof(words), count - done);
        if (writing && copy_from_user(words, buffer + done, n)) return done ? done : -EFAULT;
        for (i = 0; i < n / 4; i++) {
            void __iomem *p = l->ddr + physical_offset(*pos + done + i * 4);
            if (writing) writel_relaxed(words[i], p);
            else words[i] = readl_relaxed(p);
        }
        if (writing) {
            /* Complete CPU writes to noncacheable memory BEFORE a later LOAD/RUN. */
            wmb();
            readl(l->ddr + physical_offset(*pos + done + n - 4));
            mb();
        } else {
            rmb();
            if (copy_to_user(buffer + done, words, n)) return done ? done : -EFAULT;
        }
        done += n;
    }
    *pos += done;
    if (live && writing) l->filled += done;
    return done;
}
static ssize_t transfer(struct file *f, char __user *b, size_t n, loff_t *p, bool writing)
{
    struct lab *l = f->private_data;
    ssize_t result;
    mutex_lock(&l->lock);
    result = transfer_locked(f, b, n, p, writing);
    mutex_unlock(&l->lock);
    return result;
}
static ssize_t lab_read(struct file *f, char __user *b, size_t n, loff_t *p)
{ return transfer(f, b, n, p, false); }
static ssize_t lab_write(struct file *f, const char __user *b, size_t n, loff_t *p)
{ return transfer(f, (char __user *)b, n, p, true); }
static long stream_ioctl(struct lab *l, unsigned int cmd, unsigned long arg)
{
    struct streamop op;
    struct streamop_v2 v2;
    u32 slot_index = 0;
    bool arm = cmd == STREAM_ARM || cmd == STREAM_ARM_V2;
    if (cmd == STREAM_END) {
        if (!quiet(l)) return -EBUSY;
        l->armed = false;
        return 0;
    }
    if (cmd == STREAM_ARM_V2 || cmd == STREAM_COMMIT_V2) {
        if (copy_from_user(&v2, (void __user *)arg, sizeof(v2))) return -EFAULT;
        op = v2.op; slot_index = v2.slot_index;
    } else if (copy_from_user(&op, (void __user *)arg, sizeof(op))) return -EFAULT;
    /* Check before address arithmetic, also for COMMIT. Legacy ABI binds slot zero. */
    if (slot_index >= STREAM_SLOTS) return -EINVAL;
    if (arm) {
        if (!streaming || !optimized || !identity(l) || !(readl(l->csr + 64) & BIT(31))) return -EOPNOTSUPP;
        if (!quiet(l) || l->armed) return -EBUSY;
        if (!op.session || !op.run || !op.request || !op.generation ||
            op.bytes != (cmd == STREAM_ARM_V2 ? STREAM_STRIDE : STREAM_BYTES) ||
            (op.flag_offset != STREAM_MB + 128 && op.flag_offset != STREAM_MB + 192)) return -EINVAL;
        if (readl(l->ddr + physical_offset(op.flag_offset))) return -EINVAL;
        l->stream = op; l->slot_index = slot_index; l->filled = 0; l->committed = false;
        l->expires = jiffies + 30 * HZ; l->armed = true;
        return 0;
    }
    if (!l->armed || slot_index != l->slot_index || memcmp(&op, &l->stream, sizeof(op))) return -ESTALE;
    if (l->committed) return -EALREADY;
    if (!stream_live(l) || !stream_request(l)) return -EBUSY;
    if (l->filled != l->stream.bytes) return -ENODATA;
    /* CPU Device writes have completed on BOTH interleaved channels before flag.
     * No cacheable alias exists. Read both channels back, then publish separately. */
    wmb();
    readl(l->ddr + physical_offset(STREAM_SLOT + slot_index * STREAM_STRIDE + op.bytes - 4));
    readl(l->ddr + physical_offset(STREAM_SLOT + slot_index * STREAM_STRIDE + op.bytes - 68));
    mb();
    writel(op.generation, l->ddr + physical_offset(op.flag_offset));
    mb(); readl(l->ddr + physical_offset(op.flag_offset));
    l->committed = true;
    return 0;
}
static long lab_ioctl_locked(struct file *f, unsigned int cmd, unsigned long arg)
{
    struct lab *l = f->private_data;
    struct regop op;
    if (cmd == STREAM_ARM || cmd == STREAM_COMMIT || cmd == STREAM_END ||
        cmd == STREAM_ARM_V2 || cmd == STREAM_COMMIT_V2)
        return stream_ioctl(l, cmd, arg);
    if (copy_from_user(&op, (void __user *)arg, sizeof(op))) return -EFAULT;
    if (cmd == META_READ) {
        switch (op.offset) {
        case 0: op.value = 1; break; /* full reservation / PFN checks passed */
        case 1: op.value = clk_get_rate(l->clock); break;
        case 2: op.value = readl(l->afi) & 3; break;
        case 3: op.value = readl(l->afi + 0x14) & 3; break;
        case 4: op.value = (readl(l->afi_fs) >> 8) & 3; break;
        case 5: op.value = optimized ? readl(l->afi1) & 3 : 0xffffffffU; break;
        case 6: op.value = optimized ? readl(l->afi1 + 0x14) & 3 : 0xffffffffU; break;
        case 7: op.value = optimized ? readl(l->csr + 0x3f0) : 0xdeadbeefU; break;
        case 8: op.value = optimized; break;
        case 9: op.value = streaming; break;
        case 10: op.value = STREAM_SLOTS; break;
        case 11: op.value = 2; break; /* stream ABI v2; v1 remains slot-zero-only */
        default: return -EINVAL;
        }
    } else {
        if ((op.offset & 3) || op.offset >= 0x400) return -EINVAL;
        if (cmd == REG_READ) op.value = readl(l->csr + op.offset);
        else if (cmd == REG_WRITE) {
            if (!(op.offset == 8 || op.offset == 16 || op.offset == 20 || op.offset == 56 ||
                  op.offset == 80 || (op.offset >= 96 && op.offset < 128))) return -EPERM;
            if (op.offset == 8) {
                if (op.value & ~7U) return -EINVAL;
                if ((op.value & 3) && (!identity(l) || !quiet(l))) return -EBUSY;
                if ((op.value & 3) == 3) return -EINVAL;
                if (op.value & 3) { wmb(); mb(); }
            }
            writel(op.value, l->csr + op.offset);
            mb();
        } else return -ENOTTY;
    }
    return copy_to_user((void __user *)arg, &op, sizeof(op)) ? -EFAULT : 0;
}
static long lab_ioctl(struct file *f, unsigned int cmd, unsigned long arg)
{
    struct lab *l = f->private_data;
    long result;
    mutex_lock(&l->lock);
    result = lab_ioctl_locked(f, cmd, arg);
    mutex_unlock(&l->lock);
    return result;
}
static const struct file_operations lab_fops = {
    .owner = THIS_MODULE, .open = lab_open, .release = lab_close,
    .read = lab_read, .write = lab_write, .llseek = lab_seek, .unlocked_ioctl = lab_ioctl,
};
static int lab_probe(struct platform_device *pdev)
{
    struct device *dev = &pdev->dev;
    struct device_node *node;
    struct resource memory;
    struct lab *l;
    unsigned long pfn;
    int ret;
    if ((!optimized && clock_hz != 50000000) ||
        (optimized && clock_hz != 50000000 && clock_hz != 75000000 && clock_hz != 100000000))
        return -EINVAL;
    if (optimized && clock_hz > OPT_MAX_CLOCK) return -ERANGE;
    node = of_parse_phandle(dev->of_node, "memory-region", 0);
    if (!node) return -EINVAL;
    ret = of_address_to_resource(node, 0, &memory);
    if (ret || memory.start != DDR_BASE || resource_size(&memory) != DDR_SIZE ||
        !of_property_read_bool(node, "no-map") || of_property_read_bool(node, "reusable")) {
        of_node_put(node); return -EINVAL;
    }
    /* A runtime overlay cannot fake this check: every target PFN must be outside
     * Linux's ordinary linear map, as established during early boot. */
    for (pfn = DDR_BASE >> PAGE_SHIFT; pfn < (DDR_BASE + DDR_SIZE) >> PAGE_SHIFT; pfn++) {
        /* pfn_valid only says a struct page exists; NOMAP pages can still have
         * descriptors. ARM64's mapping predicate is the relevant safety check. */
        if (pfn_is_map_memory(pfn)) {
            dev_err(dev, "reservation still has linear-mapped PFN %lx\n", pfn);
            of_node_put(node); return -EPERM;
        }
    }
    of_node_put(node);
    l = devm_kzalloc(dev, sizeof(*l), GFP_KERNEL);
    if (!l) return -ENOMEM;
    mutex_init(&l->lock);
    l->clock = devm_clk_get(dev, "core");
    if (IS_ERR(l->clock)) return dev_err_probe(dev, PTR_ERR(l->clock), "core clock lookup\n");
    /* EMIO95 = Linux GPIO173, the exact bank5/bit31 used by the matched psu_init. */
    l->reset = devm_gpiod_get(dev, "reset", GPIOD_OUT_HIGH);
    if (IS_ERR(l->reset)) return dev_err_probe(dev, PTR_ERR(l->reset), "EMIO95 reset GPIO\n");
    ret = clk_set_rate(l->clock, clock_hz);
    if (ret) return dev_err_probe(dev, ret, "core clock set rate\n");
    ret = clk_prepare_enable(l->clock);
    if (ret) return ret;
    if (clk_get_rate(l->clock) < clock_hz - clock_hz / 1000 || clk_get_rate(l->clock) > clock_hz + clock_hz / 1000) {
        ret = -ERANGE; goto disable;
    }
    /* AFIFM2 indices 4/5, fabric-width 0 = HP0 128-bit. */
    l->afi = devm_ioremap(dev, 0xfd380000, 0x1000);
    if (!l->afi) { ret = -ENOMEM; goto disable; }
    if (readl(l->afi) & 3) {
        ret = zynqmp_pm_afi(4, 0);
        if (ret) { dev_err(dev, "AFI HP0 read config: %d\n", ret); goto disable; }
    }
    if (readl(l->afi + 0x14) & 3) {
        ret = zynqmp_pm_afi(5, 0);
        if (ret) { dev_err(dev, "AFI HP0 write config: %d\n", ret); goto disable; }
    }
    if ((readl(l->afi) & 3) || (readl(l->afi + 0x14) & 3)) { ret = -EIO; goto disable; }
    if (optimized) {
        l->afi1 = devm_ioremap(dev, 0xfd390000, 0x1000);
        if (!l->afi1) { ret = -ENOMEM; goto disable; }
        if (readl(l->afi1) & 3) {
            ret = zynqmp_pm_afi(6, 0); if (ret) goto disable;
        }
        if (readl(l->afi1 + 0x14) & 3) {
            ret = zynqmp_pm_afi(7, 0); if (ret) goto disable;
        }
        if ((readl(l->afi1) & 3) || (readl(l->afi1 + 0x14) & 3)) { ret = -EIO; goto disable; }
    }
    /* HPM0 is 32-bit. Preserve every other AFI_FS bit while the core is reset. */
    l->afi_fs = devm_ioremap(dev, 0xfd615000, 0x1000);
    if (!l->afi_fs) { ret = -ENOMEM; goto disable; }
    if (readl(l->afi_fs) & 0x300) {
        ret = zynqmp_pm_afi(14, readl(l->afi_fs) & ~0x300U);
        if (ret) { dev_err(dev, "AFI HPM0 config: %d\n", ret); goto disable; }
    }
    if (readl(l->afi_fs) & 0x300) { ret = -EIO; goto disable; }
    l->ddr = devm_ioremap_resource(dev, &memory);
    if (IS_ERR(l->ddr)) { ret = PTR_ERR(l->ddr); goto disable; }
    l->csr = devm_ioremap(dev, CSR_BASE, 4096);
    if (!l->csr) { ret = -ENOMEM; goto disable; }
    gpiod_set_value_cansleep(l->reset, 0);
    msleep(20);
    if (!identity(l)) { ret = -ENODEV; goto hold_reset; }
    // Never overclock a bitstream whose declared timing target is lower.
    if (optimized && clk_get_rate(l->clock) > (unsigned long)readl(l->csr + 68) * 1000 + 1000) {
        ret = -ERANGE; goto hold_reset;
    }
    writel(0, l->csr + 8);
    if (!quiet(l)) { ret = -EBUSY; goto hold_reset; }
    l->misc.minor = MISC_DYNAMIC_MINOR;
    l->misc.name = "otpu_linux";
    l->misc.fops = &lab_fops;
    l->misc.mode = 0600;
    atomic_set(&l->owner, 0);
    ret = misc_register(&l->misc);
    if (ret) goto hold_reset;
    platform_set_drvdata(pdev, l);
    dev_info(dev, "no-map 1GiB checked; uncached IO; optimized=%d clock=%lu fixed identity OK\n", optimized, clk_get_rate(l->clock));
    return 0;
hold_reset:
    gpiod_set_value_cansleep(l->reset, 1);
disable:
    clk_disable_unprepare(l->clock);
    return ret;
}
static int lab_remove(struct platform_device *pdev)
{
    struct lab *l = platform_get_drvdata(pdev);
    misc_deregister(&l->misc);
    writel(0, l->csr + 8);
    if (!quiet(l)) {
        dev_err(&pdev->dev, "Bridge not drained; refusing reset/clock-off\n");
        return -EBUSY;
    }
    gpiod_set_value_cansleep(l->reset, 1);
    clk_disable_unprepare(l->clock);
    return 0;
}
static const struct of_device_id lab_ids[] = {{ .compatible = "hsa,opentpu-linux-v1" }, {}};
MODULE_DEVICE_TABLE(of, lab_ids);
static struct platform_driver lab_driver = {
    .probe = lab_probe, .remove = lab_remove,
    .driver = { .name = "otpu_linux", .of_match_table = lab_ids },
};
module_platform_driver(lab_driver);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Reserved-memory ZCU102 D128, legacy and dual-HP/four-read profiles");
