# 机器人应用分层

## 调用方向

```text
FeishuAdapter / QQAdapter (MultiBotOrchestrator 管理多实例)
        ↓
MessageContext（含 event_type；由 mention_utils 统一清洗 @ 提及）
        ↓
FeatureRouter → FeatureHandler / ModRegistry（已注册 BotMod）
        │                 └─ 未命中显式命令时可经 AIModDispatcher → Qwen /dispatch
        │                    生成合成上下文并重新路由到目标 Mod
        ↓
ResponsePlan / AsyncTask
        ↓
WorkScheduler（优先级 + 按群公平调度）/ Domain Service
        ↓
DeliveryGateway（dispatch.py）
        ↓
FeishuAdapter / QQAdapter
```

Adapter 只处理平台协议、身份隔离、资源上传下载和消息收发。Adapter 不选择具体业务功能。

## 模块职责

| 模块 | 职责 |
| --- | --- |
| `application/context.py` | 与平台无关的消息、资源和提及上下文 |
| `application/mention_utils.py` | 统一清洗 `@` 提及（`strip_all_mentions`）与提取真实目标用户（`extract_target_mentions`） |
| `application/runtime.py` | `BotRuntime` 运行时依赖容器（store、delivery、channel、锁与辅助回调） |
| `application/card_actions.py` | `CardActionRegistry` 卡片交互动作注册与分发 |
| `application/mods/` | 可插拔 Mod 协议与实现（`base.py`、`registry.py`、`christmas_mod.py` 等） |
| `application/router.py` | 按显式优先级选择一个主功能或事件处理器 |
| `application/features/` | 命令匹配与业务用例编排 |
| `application/ai_mod_dispatcher.py` | `AIModDispatcher` 结合 Mod 目录与 Qwen `/dispatch` 进行意图路由 |
| `application/response.py` | 描述待发送消息与异步任务 |
| `application/work_scheduler.py` | 有界队列、优先级与按群公平调度、超时、熔断、降级与指标快照 |
| `application/multi_bot.py` | `MultiBotOrchestrator` 多机器人生命周期管理、健康追踪与辅助实例分发 |
| `application/inference_dispatch.py` | 奶图和豆包模型的全局串行推理 |
| `application/dispatch.py` | 消息发送并发、每群顺序和语音配对 |
| `domain/` | 不依赖平台与网络的业务规则 |
| `integrations/` | TTS、千问群聊（`mention_chat.py`）、社交平台、图鉴文档等外部能力 |
| `adapters/` | 飞书和 QQ 的协议实现 |

## Mod 架构（可插拔玩法扩展）

为避免继续向 `bot.py` 堆叠命令分支、卡片回调和帮助文案，新玩法统一以 **Mod** 形式接入：

- **协议与元数据（`application/mods/base.py`）**：
  - `BotMod` 协议与 `BaseBotMod` 基类定义 `matches(context) -> bool` 与 `handle(context, runtime) -> ResponsePlan`。
  - `ModSpec` 声明 `mod_id`、`name`、`category`（对应帮助分类）、`priority`、`workload`、`help_entries`（`ModHelpEntry`）、`ai_cues`（`ModAITool`）及 `card_actions`。
- **运行时注入（`application/runtime.py`）**：
  - `BotRuntime` 以显式数据类向 Mod 暴露 `store`、`delivery`、`channel`、`platform`、`chat_message_locks`、`banners`、`resolve_user_label`、`resolve_milk_plan_label`、`upload_feishu_card_image`、`ai_dispatcher`、`multi_bot_orchestrator` 及 `now()` / `chat_lock()` / `run_blocking()` / `send_message()` / `update_card_message()` 等运行时能力，Mod 不直接依赖 `bot.py` 或具体 Adapter。
- **统一注册表（`application/mods/registry.py`、`application/mods/__init__.py`）**：
  - `build_default_mod_registry()` 构建默认注册表，`ModRegistry.register(mod)` 注册并防重；
  - `to_feature_handlers(runtime)` 自动包装为 `FeatureHandler` 接入 `FeatureRouter`；
  - `help_entries_for_section(section, now=None)` / `help_text_for_section(section, now=None)` **自动生成帮助条目**，新 Mod 无需手改 `format_help_message`；
  - `export_ai_catalog(now=None)` 自动向 Qwen 导出 `{mod_id, name, category, cues, description, example}` 工具目录；
  - `register_card_actions(card_registry, runtime=None)` 将 Mod 声明的卡片回调注册到 `CardActionRegistry`。
- **卡片动作分发（`application/card_actions.py`）**：
  - `CardActionRegistry` 通过 `register(action_name, handler, replace=False)` 与 `dispatch(event, runtime)` 取代 `bot.py` 中硬编码的 `if action == ...` 分支。
- **示范实现**：`application/mods/christmas_mod.py`（`ChristmasMod`）将圣诞活动逻辑、卡片回调与自动帮助完整迁出 `bot.py`。

## 多机器人编排与公平调度

- **优先级与按群公平调度（`application/work_scheduler.py`）**：
  - `WorkScheduler` 支持 `HIGH`（交互命令/卡片回调）、`NORMAL`（常规任务）、`LOW`（主动推送/后台任务）优先级，并结合按群公平调度，避免单一活跃群或慢速主动推送饿死其他群的交互命令。
  - 提供 `LaneStats` 与 `snapshot()`，输出各通道 `queued`、`active`、`completed`、`failed`、`degraded`、`circuit_open` 等运行态指标，用于健康检查与监控。
- **多机器人编排（`application/multi_bot.py`）**：
  - 定义 `BotRole`（`"primary"` / `"auxiliary"`）与 `BotDescriptor`（`instance_id`、`platform`、`role`、`capabilities`、权重/最大并发）。
  - `MultiBotOrchestrator` 统一管理飞书主实例、QQ 主实例及图片/语音/广播等辅助机器人实例的生命周期、健康状态（`healthy`/`degraded`/`stopped`）与隔离任务监督。
  - 提供 `select_bot(platform, capability=..., preferred_id=...)`（健康感知 + 最小负载路由与降级回退）、`dispatch_auxiliary(capability, fn)`（有界并发与超时隔离，防止辅助实例异常拖垮主实例）以及 `health_snapshot()`。

## Qwen AI Mod 路由（`AIModDispatcher` + `/dispatch`）

- **动态工具目录**：`ModRegistry.export_ai_catalog()` 输出 `{mod_id, name, cues, description, example}`，同时供 `integrations/mention_chat.py`（`match_command_hints` / `choose_chat_reply` 的 `mod_catalog` 参数）与 `AIModDispatcher` 消费，新增 Mod 即可被 Qwen 自动感知。
- **Qwen 推理端（`deploy/qwen/service.py`）**：
  - 保留原有 `POST /reply` 接口完全向后兼容；
  - 新增 `POST /dispatch`（复用 Bearer 鉴权与非阻塞槽位锁），接收 `{message, tools}`，以低温度结构化输出决定调用某个 Mod（`{"action": "invoke", "mod_id": "...", "command": "..."}`）或保持普通闲聊（`{"action": "chat"}`）。
- **应用层调度器（`application/ai_mod_dispatcher.py`）**：
  - `AIModDispatcher` 先基于 Mod `cues` 做本地快速预筛（普通闲聊不额外请求 `/dispatch`），并在 Qwen 离线/503/超时时回退到本地确定性规则；
  - 严格按已注册 `mod_id` 白名单校验 Qwen 返回结果，拒绝未知 `mod_id` 或空命令；
  - 通过 `build_synthetic_context(context, command)` 生成合成 `MessageContext`，将 AI 选定的命令重新送入 `FeatureRouter` / `ModRegistry` 执行。

## 强制边界

- `application/features/` 禁止导入 `bot`、`adapters`、`persistence` 和具体 `integrations`。
- `application/features/` 禁止直接调用 `send`、`update_card`，禁止自行调用 `asyncio.create_task`、`asyncio.to_thread` 或创建锁。
- `application/mods/` 只能通过 `BotRuntime` 访问运行时能力，禁止直接导入 `bot` 或 `adapters`。
- 高消耗工作只能作为 `AsyncTask` 提交给 `WorkScheduler`。
- Feature 只能返回 `ResponsePlan`；发送由 `DeliveryGateway` 执行。
- 一条消息或业务事件只选择一个主 Feature / Mod；主动推送属于独立后台任务。
- 新功能必须新增或扩展 Feature / Mod，不得继续向 `bot.py` 添加业务分支。

边界由 `scripts/check_architecture.py` 扫描（默认放行历史遗留的 `drift_bottle.py` 允许上限并阻断新增违规，加 `--strict` 可检查全部历史遗留项）。

## 功能注册

| 状态 | 功能 |
| --- | --- |
| Mod（`application/mods/`） | 圣诞活动（`christmas_mod.py`，含自动帮助与卡片回调注册） |
| 独立 Feature | 帮助、初始化、管理、语音、社交链接 |
| 命令 Feature | 奶名、奶签、奶字、企业表情、随机奶图、HDR、怪图、纠正、猜图、排行、图鉴、日报统计、抖音点播 |
| 消息 Feature | 主动内容、奶图识别、豆包过滤、接龙、未知命令兜底 |
| 事件 Feature | 新人欢迎、卡片纠正 |

已有业务函数通过 `CallbackFeature` 统一接入 `FeatureRegistry`，新玩法通过 `ModRegistry` 统一注册并自动同步到帮助文档、卡片回调表和 Qwen AI 目录。

## 快速原子发布（`scripts/fast_deploy.sh`）

生产机 `tx` 上通过 systemd drop-in `/etc/systemd/system/nailong-bot.service.d/90-voice-client.conf` 将 `PYTHONPATH` 指向 `/opt/nailong-bot/voice-releases/<release>/src`。仅同步 `/opt/nailong-bot/src/` 会被该 drop-in 覆盖而静默运行旧代码。

日常发布统一使用 `scripts/fast_deploy.sh`（`scripts/deploy.sh` 仅用于首次全量初始化 venv/依赖/模型权重）：

```bash
# 1. 标准快速原子发布（本地预检 → 同步独立 release 目录与 /opt/nailong-bot/src →
#    原子切换 current-src 软链与 90-voice-client.conf → 重启并校验健康与进程 PYTHONPATH → 保留最近 10 个版本）
./scripts/fast_deploy.sh tx

# 预览所有步骤（不产生任何 SSH/rsync 副作用）
./scripts/fast_deploy.sh --dry-run tx

# 紧急热修跳过本地 preflight
./scripts/fast_deploy.sh --skip-checks tx

# 2. 秒级回滚到上一个 release 并重新做健康与 PYTHONPATH 校验
./scripts/fast_deploy.sh --rollback tx

# 3. 查看线上当前 release、服务状态与活进程真实 PYTHONPATH
./scripts/fast_deploy.sh --status tx

# 4. 同步 deploy/qwen/service.py 并重启 nailong-qwen
./scripts/fast_deploy.sh --qwen <qwen_host>
```
