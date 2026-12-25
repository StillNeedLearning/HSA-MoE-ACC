# 小园区地图配置

[map.json](map.json) 是现有园区的静态配置。当前默认地图指向 [worlds/campus.sdf](../../worlds/campus.sdf)，坐标使用 Gazebo ENU，东为 x 正方向、北为 y 正方向、高度为 z，长度单位为米。

[layout.py](../../tools/layout.py) 在进程启动时读取并校验配置，再向各模块提供原有常量。本次迁移保留 8 个地标的编号、顺序、站位和 4 件货物的初始分布。控制台、并行任务校验、MCP 能力声明和本地规划共用这些数据。运行中的服务不会热更新。

## 字段说明

| 配置项 | 作用 |
|---|---|
| `world`、`ground_size_m` | 项目 `worlds/` 下的 SDF 文件名，地面碰撞盒的宽、长、厚度 |
| `flight` | 以原点为中心的 x、y 规划半宽，网格步长，巡航高度上下限，目标点候选高度 |
| `sites`、`names`、`aliases` | 各地标的平面坐标、用途、显示名和附加名称。地标编号的插入顺序也决定工具枚举顺序 |
| `recognition_order` | 中文识别顺序。基地由返航逻辑单独处理 |
| `inspection_sites` | MCP 允许巡检的地标列表 |
| `landing_xy` | 各站可起降位置。接近高度取巡航高度下限，实际位置可与访问点错开 |
| `blocks` | 与同名 SDF 建筑核对的平面轮廓，顺序为中心 x、中心 y、宽和长 |
| `roads`、`pad_bypass` | 地面折线道路和中央起降坪周围的八角绕行线，道路交叉处需要共享顶点 |
| `no_fly` | 矩形限飞区域。几何碰撞和区域限制分别校验 |
| `initial_inventory` | 货物编号、名称、千克数和初始站点，仅在场景尚无库存记录时使用 |

## 离线校验

在 `campus-sim` 目录执行以下检查。第一条命令重建生成资源，需系统 Python 安装 Pycairo。后续测试用临时文件验证配置错误和几何不一致。

```bash
/usr/bin/python3 -B tools/build.py
python3 -B tools/check.py
python3 -B -m unittest discover -s tools -p 'test_layout.py'
python3 -B -m unittest discover -s tools -p 'test_navigation.py'
python3 -B -m unittest discover -s tools -p 'test_rover.py'
```

配置加载时检查站点引用、网格、高度、库存、道路连通性和字段重复。飞行规划读取 SDF 时还会核对地标、地面和主要建筑碰撞盒。几何边界和可达性仍需通过离线测试验证。

## 适用范围

`layout.load_map(path)` 可以独立检查另一份 JSON，不改变当前进程的地图。现阶段只接入了小园区，尚未实现整套系统跨地图切换。以下工作仍与地图相关。

- Gazebo 的实际地形、建筑高度、其余障碍物、生成点和小车车库由 SDF 描述。维护时需同步更新 SDF 与相应配置。变更后运行 `/usr/bin/python3 -B tools/build.py` 重建网格和贴图。
- PX4 启动脚本、控制台的示意建筑和部分绘图比例仍按小园区设计。模型提示词和部分自然语言规则仍列举现有地标，新增地标需要单独验证。
- 基地和充电站仍分别使用 `BASE` 和 `CHARGER`。地标用途用于记录，实际巡检许可由 `inspection_sites` 控制。
- `HSA_SCENARIO` 只隔离运行时电量、库存和停靠记录。切换到其他地图时应配合独立场景，避免复用旧地图已有的状态。
