"""One hundred independent annotated training records. No benchmark reads."""
from samples import record, paired, block, save
from collections import Counter
def train():
    out=dict(prefix='S',rows=[],packets=[])
    block(out,'single',"""
DNX|无人机这班直接飞去通信塔，不用巡视。
RNM|小车到医疗站门口报到。
DNY|把无人机调往码头，抵达就行。
RNB|B区是本次小车调度的终点。
DNC|给无人机指定落点附近的C区，只要过去。
RNH|小车这次就返回自己的基地吧。
DNAC|飞行任务给无人机，先到A区再到C区。
RNBY|小车按B区、码头的次序走一趟。
DIA|查一下A区现场吧，无人机负责。
RIM|这次只给小车安排医疗站的例行巡检。
DIX|请无人机执行通信塔的检查工作。
RIC|C区需要巡逻，调小车过去巡逻。
DIY|飞行的那一台专程巡视码头。
RIXM|小车按先塔后站的顺序巡检通信塔和医疗站。
DICA|无人机巡检清单为C区、A区，按列出的顺序。
RIA|轮子那台到A区做巡查。
DC|让无人机把电补上，别给它安排别的。
RC|今天给小车的唯一任务是充电。
DC|飞行设备先去充个电就好。
RC|地面车现在进站补能。
DVM|先规划无人机去医疗站的路线就行，不要执行。
RVX|想看看小车怎么去通信塔，只画线路。
DVCY|预览无人机经C区到码头的线路，暂不派发。
RVH|小车的回基地路线请先展示给我，保持不动。
""")
    block(out,'freight',"""
RTMED8:YM|请给医疗站补给医疗物资，用小车从码头运过去。
RTBOX1:AX|备件箱需要用小车送往通信塔。
DTKIT05:YB|让无人机从码头把检测包送去B区。
RTBOX10:CM|用能装得下它的设备把BOX10运至医疗站。
RTKIT05:YA|小车把码头的检测包转运到A区。
RTMED8:YC|MED8要转移到C区，麻烦从库存地安排能运的设备。
DTKIT05:YM|医疗站等着检测包，安排无人机把它运到医疗站。
RTBOX1:AB|给B区送去BOX1，请小车负责。
RPMED8:Y|请小车把码头的医疗物资装好先等着，暂不配送。
RPKIT05:Y|把KIT05装上小车，到装好这步就结束。
RPBOX10:C|小车开去C区装上设备箱，装完不要再走。
DPKIT05:Y|无人机去码头领取检测包，先带着别送。
""")
    for spec,text,cargo,agent in [
       ('RUMED8:X','小车带的MED8请卸在通信塔。','MED8','R'),
       ('DUKIT05:C','无人机把带着的检测包卸到C区。','KIT05','D'),
       ('RUBOX10:B','让小车到B区卸下已装车的设备箱。','BOX10','R'),
       ('RUBOX1:M','备件箱已经在车上了，请小车在医疗站卸货。','BOX1','R')]:
        record(out,'freight',text,spec,hold=(cargo,agent))
    block(out,'multi',"""
RNM DC|小车前往医疗站，同时无人机去充电。
DIX RC|无人机巡查通信塔，小车这会儿去补能。
RIB DNC|小车检查B区，另一边让无人机飞往C区。
DIA RIM|请同时巡检两处，无人机去A区巡检，小车去医疗站巡检。
RNA DNY|两台一起动，小车去A区，无人机去码头。
DIC RNY|空中巡检C区，地面小车开到码头。
RTMED8:YB DIA|小车把医疗物资从码头送到B区，同时无人机巡查A区。
DTKIT05:YX RIC|无人机把检测包送往通信塔，小车执行C区巡检。
RIX DNM|派小车巡检通信塔，无人机到医疗站。
RC DNB|补电交给小车，无人机调到B区，两件事同时办。
DC DIX|只有无人机出动，先去充电，随后巡检通信塔。
RIA RC|让小车检查A区，结束后去充电。
DNM DIB|无人机到医疗站后再去巡查B区。
RC RNA|小车先去充电，之后开到A区。
DIA DNH|无人机巡检A区后返回基地。
RNX RIY|小车开到通信塔，随后去码头巡检。
DIYM DNH|无人机巡检码头和医疗站，按这个顺序，最后回基地。
RIB RNM|小车巡查B区之后请它前往医疗站。
DC DNA|让无人机完成充电再飞到A区。
RIC RNH|小车绕C区做巡检，完事儿就回基地。
""")
    for text,yes,dev,b in [
        ('现在就叫无人机去A区，不允许换设备或加插充电。','DNA','D',(87,63)),
        ('小车立即去码头做检查，电量太低就拒绝。','RIY','R',(75,83)),
        ('这班只允许无人机飞到C区，不补电。','DNC','D',(62,80)),
        ('限小车出发前往B区，不能动就拒绝。','RNB','R',(71,53))]:
        low=(6,b[1]) if dev=='D' else (b[0],7)
        paired(out,'energy',text,(yes,dict(battery=b)),('',dict(battery=low,why='电量不足')))
    for text,t in [
      ('只派电量足以出发的一台去巡检通信塔。','IX'),
      ('去A区报到只需要一台设备，选能直接走的。','NA'),
      ('挑一台无需充电的设备去B区巡查。','IB'),
      ('挑剩余电量较高的设备前往码头。','NY')]:
        a,b=((89,57),(42,91)) if t=='NY' else ((72,7),(8,86))
        paired(out,'choose',text,('D'+t,dict(battery=a)),('R'+t,dict(battery=b)))
    paired(out,'stock','叫小车去医疗站装载MED8后等候。',('RPMED8:M',dict(moved={'MED8':'M'})),('',dict(moved={'MED8':'C'},why='货位不对')))
    paired(out,'stock','小车把当前仓位的检测包送到医疗站。',('RTKIT05:BM',dict(moved={'KIT05':'B'})),('RTKIT05:AM',dict(moved={'KIT05':'A'})))
    paired(out,'stock','小车直接卸载车上的备件箱到码头。',('RUBOX1:Y',dict(hold=('BOX1','R'))),('',dict(why='未装货')))
    paired(out,'stock','安排无人机从实际存放处取KIT05，装好待命。',('DPKIT05:A',dict(moved={'KIT05':'A'})),('DPKIT05:X',dict(moved={'KIT05':'X'})))
    block(out,'negative',"""
|派无人机去停车楼巡检。|没有该地标
|请让小车走到松林公寓。|没有该地标
|预览一下无人机前往水库的航线。|没有该地标
|小车去C区，再去公交总站。|部分地点无效
|医疗物资请无人机送至A区，禁止小车参与。|超载
|用无人机去搬那件十公斤设备箱到码头。|超载
|明确要求无人机装走一公斤的备件箱。|达到排他上限
|把货物TOOL99用车运到B区。|没有该货号
|小车先去码头装载设备箱，别送货。|取货地不对
|让小车在通信塔卸掉它带着的医疗物资。|没有装货
|让无人机把带着的检测包卸到码头。|没有装货
|让无人机把检测包从码头运回码头。|起终点相同
|让它去那边。|缺少目标
|把BOX10送过去，用小车。|没有终点
|让无人机飞到A区，同时让小车去杂货店。|部分任务无效
|让小车到C区拧紧机器的螺丝。|没有操作技能
""")
    return out
if __name__=='__main__':
    out=train()
    assert len(out['rows'])==100
    save(out,'train')
