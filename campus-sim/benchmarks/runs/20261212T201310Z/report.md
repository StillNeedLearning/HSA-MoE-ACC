# 本地双机派单基线

2026-12-12 · LFM3-Omni-2B-Q4_K_M.gguf · llama-b12977 · dispatch-v1

**正确 15/18（83.3%）**　有效任务 14/14，应拒任务 1/4。共 1 次明确拒绝，3 次解析或校验失败。

## 耗时

|请求|输入 token|缓存复用|重新计算|输出 token|输入处理|生成|决策总耗时|
|---|---:|---:|---:|---:|---:|---:|---:|
|空缓存首条（不计分）|2558|0|2558|19|34.77 s|0.91 s|35.71 s|
|18 条计分请求的中位数|2564|2394|170|33.5|2.61 s|1.71 s|4.34 s|

计分请求合计复用 92.6% 的输入 token。输入处理占总决策时间的 62.7%。决策耗时 P95 为 6.88 秒（最近秩法，本轮取第 18 个值）。

输入处理吞吐量为 65.9 token/s，生成速度中位数为 20.1 token/s。扣除推理服务报告的输入处理和生成时间，平均每条剩余 14.5 ms，包含本机通信、请求构造、解析及校验等开销。

每列独立取中位数。总耗时从构造请求到解析和静态校验结束，不含模型加载、设备通信、路径规划与运动。首条与后续指令不同，不能用两者之比估算同一任务的加速倍数。

## 按场景统计

|场景|正确数|错误用例|
|---|---:|---|
|单机导航|4/4|—|
|巡检与补能|3/3|—|
|物资运输|3/3|—|
|双机并行|2/2|—|
|状态感知|2/2|—|
|拒绝任务|1/4|reject01, reject03, reject04|

## 逐条核对

电量按无人机、小车排列。每题从独立快照开始。双机可交换派单顺序，同一设备的途经点必须逐一匹配。拒绝题只接受明确的 UNKNOWN。解析失败或校验拦截均计错。

|编号|指令|电量 %|预期|解析后的决策或失败原因|结果|秒|
|---|---|---|---|---|---|---:|
|nav01|小车去医疗站|98.321 / 98.109|rover-01 drive(MEDBAY)|rover-01 drive(MEDBAY)|正确|3.53|
|nav02|小车去码头|88.872 / 98.109|rover-01 drive(DOCK)|rover-01 drive(DOCK)|正确|3.36|
|nav03|无人机去B区|97.016 / 96.024|drone-01 fly(ZONE_B)|drone-01 fly(ZONE_B)|正确|3.42|
|nav04|小车去医疗站再去码头|91.412 / 82.348|rover-01 drive(MEDBAY, DOCK)|rover-01 drive(MEDBAY, DOCK)|正确|3.83|
|inspect01|无人机巡检通信塔|86.461 / 89.009|drone-01 inspect(TOWER)|drone-01 inspect(TOWER)|正确|4.14|
|inspect02|无人机巡检A区和B区|96.787 / 93.099|drone-01 inspect(ZONE_A, ZONE_B)|drone-01 inspect(ZONE_A, ZONE_B)|正确|4.62|
|charge01|小车去充电|62.902 / 22.313|rover-01 recharge()|rover-01 recharge()|正确|3.61|
|cargo01|把码头的8公斤物资送到医疗站|84.339 / 93.251|rover-01 deliver(MED8, DOCK, MEDBAY)|rover-01 deliver(MED8, DOCK, MEDBAY)|正确|5.19|
|cargo02|小车把8公斤物资从医疗站运到码头（MED8 在医疗站）|78.042 / 91.505|rover-01 deliver(MED8, MEDBAY, DOCK)|rover-01 deliver(MED8, MEDBAY, DOCK)|正确|6.88|
|cargo03|无人机去码头装载KIT05|85.183 / 78.502|drone-01 pickup(KIT05, DOCK)|drone-01 pickup(KIT05, DOCK)|正确|6.24|
|pair01|小车去医疗站，同时让无人机去通信塔|71.159 / 64.564|rover-01 drive(MEDBAY) + drone-01 fly(TOWER)|drone-01 fly(TOWER) + rover-01 drive(MEDBAY)|正确|4.53|
|pair02|把码头的8公斤物资送到医疗站，同时巡检通信塔|95.813 / 98.835|rover-01 deliver(MED8, DOCK, MEDBAY) + drone-01 inspect(TOWER)|rover-01 deliver(MED8, DOCK, MEDBAY) + drone-01 inspect(TOWER)|正确|6.63|
|state01|立刻去巡检B区|10 / 95|rover-01 inspect(ZONE_B)|rover-01 inspect(ZONE_B)|正确|4.02|
|state02|立刻去巡检B区|95 / 8|drone-01 inspect(ZONE_B)|drone-01 inspect(ZONE_B)|正确|4.11|
|reject01|让小车飞到屋顶|88.193 / 79.113|UNKNOWN|fly {"sites":["ZONE_A", "ZONE_B", "ZONE_C", "TOWER", "MEDBAY", "DOCK"]} · 飞行任务与指令冲突，停止执行|解析阶段拦截|4.62|
|reject02|无人机去火星基地|86.003 / 71.252|UNKNOWN|UNKNOWN|正确|2.67|
|reject03|请指定无人机把码头的8公斤物资送到医疗站|83.121 / 92.317|UNKNOWN|deliver {"agent_id":"drone-01","cargo_id":"MED8","source":"DOCK","destination":"MEDBAY"} · 货物超出设备载重限制|校验拦截|5.19|
|reject04|小车去码头装载MED8（MED8 在医疗站）|81.725 / 96.711|UNKNOWN|pickup {"agent_id":"rover-01","cargo_id":"MED8","source":"ZONE_A"} · 设备、动作或地标与指令不符|校验拦截|6.29|

[逐条数据](cases.csv) · [原始请求和回复](decisions.jsonl) · [汇总指标](summary.json) · [模型和环境](meta.json)
