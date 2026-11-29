# TskAnalyzer — 《ティンクルスターナイツ》战斗实时数据与战后最优策略复盘插件

基于 `D:\dmmplayer\rlyehshoujotaix_cl`（`DpsMeter` / `jiaxinDPScomputer`）工程架构移植，面向 **DMM GAME PLAYER Windows 64-bit Unity IL2CPP (`2021.3.25f1`)** 客户端的**纯只读观测（Read-Only Observer）**双段工具链：

1. **进程内 BepInEx 6 (IL2CPP) 插件 (`TskAnalyzer.dll`)**：
   - 启动期动态反射探测 + 单 Hook 降级隔离（23 个经 `Twinkle_StarKnightsX` 实机元数据验证的只读 Hook）。
   - 游戏内零点击遮挡（`CanvasGroup.blocksRaycasts=false`）对象池 uGUI 实时 HUD，支持 **F5 CT 轨道 / F6 乘区伤害 / F7 Buff 精确倒计时（突破 UI `+999%` 封顶）/ F8 战况与 HP 残差对账**，按住 **Shift** 瞬时隐藏。
   - 后台无锁增量落盘 `.jsonl`（`BepInEx/plugins/TskAnalyzer/logs/B-*.jsonl`），中途点击「リトライ（重开）」或异常退出也不丢失前段排轴数据。
2. **进程外离线模拟器与最优策略求解器 (`tsk_replay.py` + `_tskm_work/sim-solver/`)**：
   - 与 C# `Policy/` 共用同一套离散 CT 时间轴与 A–I 九大乘区内核（含 Over Rush `300 / 8.04×`、DEF 重量 `80`、Rumble 胜者退 `3 CT`、眩晕衰减 `25/20/15` 与 Boss `20/16/12`）。
   - 校验 `.jsonl` C#/Python 公式漂移与 HP 残差，再运行 **180 CT Beam Search** 自动输出「**实战操作轴 vs 最优解操作轴**」对比报告（支持总力战得分 `total_war` / 最大伤害 `max_damage` / 最速通关 `fastest_clear` 三种目标）。

> **合规与风险边界**：本插件严格限定为**纯只读观测**，绝不修改任何战斗数值、QTE 判定或 `Time.timeScale`。仅用于个人研究与排轴复盘，请勿用于违规冲榜场景。

---

## 1. 快速使用

### 战斗内实时查看（快捷键）
| 按键 | 功能 |
| :--- | :--- |
| `F5` | **CT 轨道视图**：0–30 CT 精确站位（含屏外 `+N`）、实时 BattleATK、WT、重量、蓄力/眩晕/修女槽 |
| `F6` | **乘区伤害视图**：角色总伤/占比/暴击率 + 最近 8 段伤害的 A–I 乘区明细与误差 |
| `F7` | **Buff 倒计时视图**：突破 UI `+999%` 封顶的真实叠加值 + 逐条 Buff 精确剩余 CT |
| `F8` | **战况对账视图**：最大单回合伤、Overkill、总力战估算分、HP 残差对账与降级告警 |
| `F9` | 开关 HUD 显隐 |
| `F10` | 切换是否显示敌方单位与敌方伤害 |
| `PageUp / PageDown` | 滚动长内容 |
| **按住 `Shift`** | 瞬时隐藏面板（松开恢复），方便点选目标 |

### 战后最优策略复盘（命令行）
```powershell
# 查看已录制的战斗日志
python tsk_replay.py --list

# 对最近一场战斗进行总力战得分最优解复盘（默认 --format all 同时输出 Markdown + JSON + 零外链交互式 HTML 报告到 BepInEx/plugins/TskAnalyzer/reports/）
python tsk_replay.py --latest

# 指定单个日志并只输出单文件 HTML 双轨时间轴复盘页（含 4 类失误归因与 A-I 乘区展开）
python tsk_replay.py --input BepInEx/plugins/TskAnalyzer/logs/B-261129-183301-0003.jsonl --format html

# 切换优化目标：最速通关 (fastest_clear) 或最大伤害 (max_damage)，可调束宽 --beam
python tsk_replay.py --latest --objective fastest_clear --beam 32

# 可选（默认关闭）：启动本地回环只读建议服务（127.0.0.1:28972），在 BepInEx/config/dev.tskanalyzer.cfg 将 EnableLiveAdvisor = true 开启 HUD 底部只读建议行
python _tskm_work/sim-solver/advisor_server.py
```

---

## 2. 构建、测试与维护

通过 `_tskm_work/Directory.Build.props` 统一解析游戏目录与版本号（默认使用仓库根目录；在独立源码目录构建时设置环境变量 `TSK_GAME_DIR` 指向游戏根目录）：

```powershell
# 可选：在游戏目录外构建时指定游戏目录
$env:TSK_GAME_DIR = "D:\dmmplayer\Twinkle_StarKnightsX"

# 1. 构建插件（0 警告 0 错误）
D:\dmmplayer\dotnet-sdk6\dotnet.exe build _tskm_work/src/TskAnalyzer.csproj -c Release

# 2. 运行 C# 纯逻辑行为测试（含 schemas/mechanics_constants.json 跨语言常量一致校验）
D:\dmmplayer\dotnet-sdk6\dotnet.exe run --project _tskm_work/tests/BehaviorTests/BehaviorTests.csproj -c Release -- --quiet

# 3. 运行 C# 变异负控闸门（每例必须让具名用例变红）
python _tskm_work/tests/negative_control.py

# 4. 运行 Python 模拟器与 Beam Search 求解器测试
python -m unittest discover -s _tskm_work/sim-solver -p "test_*.py"

# 5. 游戏版本更新后检查 23 个 Hook 符号签名是否变动（含 --selftest 负面自检；换机可设 $env:TSK_METASCAN_EXE 或 --metascan-exe）
python _tskm_work/tools/symbol_diff.py
python _tskm_work/tools/symbol_diff.py --selftest

# 6. 关闭游戏后安全部署 DLL（自动备份旧版 + SHA256 校验）
python _tskm_work/tools/deploy.py --tag v0.2.2
```

---

## 3. 设计说明与有意偏离（Architectural Notes）

为避免后续维护误解，以下两项是有意偏离早期草案并已固化进代码的工程决策：

1. **网络抓包去重采用分级窗口（`battle/start` 等战斗接口 `300ms` 突发折叠窗）**：
   - 早期草案统一去重窗口在快速点击「リトライ（重开）」时会误吞新一局的 `battle/start` 响应。
   - 现由 `Policy/NetworkDedupPolicy.cs` 改为分级窗口：战斗生命周期接口（`battle/start` / `battle/finish` 等）使用 **`300ms`** 突发折叠窗（既过滤 IL2CPP 同帧重复回调，又不误丢快速重开）；其余账号/阵容同步接口使用 **`1500ms`** 窗口。
2. **WP-1 技能数据源采用「Server-SSOT + Schema 覆写」替代第三方 Wiki 爬虫**：
   - 放弃依赖 HTML 结构易变的第三方 Wiki 爬虫，改为直接以服务端在 `battle/start` 与 `global_api_sync.jsonl` 下发的原始技能词条为唯一事实来源（**Server-SSOT**），配合 `_tskm_work/schemas/skill_overrides.schema.json` + `_tskm_work/skills/overrides.json` 处理极少数非标准多段/特殊目标覆写。
   - 换队伍、实装新角色或特殊形态时零爬虫维护即可自动解析。
