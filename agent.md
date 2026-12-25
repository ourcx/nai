# Nailong Bot Agent 开发规范（新增 Mod 指南）

本文档记录在重构后的 **Mod 插件化架构** 下新增玩法、指令、视图、定时任务与部署上线时必须遵守的规则与避坑清单。

---

## 1. 核心架构红线（禁止回退到 `bot.py` 屎山）

- **一切新指令、新玩法、新视图都是 Mod**：
  - 在 `src/nailong_classifier/application/mods/<your_mod>.py` 中继承 `BaseBotMod` 实现。
  - 只在 `src/nailong_classifier/application/mods/__init__.py` 的 `build_default_mod_registry()` 中加一行注册。
  - **禁止**向 `application/bot.py` 追加 `build_*_plan`、`handle_command_capability` 分支、手写帮助文案或硬编码 `handle_card_action` 分支。
- **模块导入边界（由 `scripts/check_architecture.py` 强制门禁）**：
  - `application/mods/` 和 `application/features/` **严禁直接导入** `bot`、`adapters`、`integrations`、`persistence`。
  - 所有外部依赖（`store`、`delivery`、`channel`、`speech_dispatcher`、`chat_lock`、上传图片、解析用户昵称等）统一通过 `runtime: BotRuntime`（或 `runtime.helper("...")`）调用。
  - 每次提交前必须确保 `uv run python scripts/check_architecture.py` 退出码为 `0`。

---

## 2. 新增一个 Mod 的标准清单（自动接通 4 大系统）

一个完整的 `BaseBotMod` 声明 `ModSpec` 后，注册进 `ModRegistry` 即可**自动接通路由、帮助卡、飞书卡片回调、千问 AI 工具目录**：

1. **`ModSpec` 元信息**（定义在 `application/mods/base.py`）：
   - `mod_id`：全局唯一 snake_case 标识（重复注册会直接报错）。
   - `name`：中文展示名。
   - `category`：归属帮助分类（`游戏` / `奶名` / `奶签` / `识图` / `表情` / `创作` / `语音` / `设置`），`help_render.py` 会按分类自动注入。
   - `priority`：路由优先级（数值越大越优先，详见第 3 节）。
   - `workload`：纯内存/快查询用 `Workload.INLINE`，绘图/外部请求/重 IO 用 `Workload.BACKGROUND`。
   - `help_entries`：`tuple[ModHelpEntry, ...]`，限时活动可传 `is_active=lambda now: ...`，非活动期自动从帮助卡隐藏。
   - `ai_cues`：`ModAITool(cues=(...), description=..., example=..., is_active=...)`，写好后千问 `AIModDispatcher` 自动发现并可调度该 Mod。
2. **消息匹配与处理**：
   - 实现 `matches(self, context: MessageContext) -> bool` 与 `async def handle(self, context: MessageContext, runtime: BotRuntime) -> ResponsePlan`。
   - 需要访问 SQLite 时，用 `await runtime.run_blocking(runtime.store.xxx, ...)`，避免阻塞事件循环。
3. **飞书卡片按钮回调**：
   - 在 Mod 的 `card_actions` 属性返回 `{ACTION_NAME: async_handler}`，启动时自动注册到 `CardActionRegistry`，无需改动 `bot.py`。
   - 回调内修改群/个人状态前务必加群锁：`async with runtime.chat_lock(event.chat_id):`。

---

## 3. 路由优先级与防劫持避坑（高频踩坑点）

- **`MilkFamilyLookupMod` 优先级是 `9_200`**：它会兜底匹配「@机器人 + @群友」的查奶名请求。
  - **规则**：任何带 `@群友` 参数的新指令（如送礼、互动、PK），`priority` **必须严格大于 `9_200`**！
  - 推荐区间：
    - 限时节日/专项活动：`11_000 – 11_999`（如 `ChristmasMod = 11_050`）
    - 高频交互玩法：`9_800 – 10_500`
    - 彩蛋口令：`9_974`（注意避免裸词与具体指令冲突；具体指令优先级应高于彩蛋或区分前缀）
    - 普通查询/视图：`8_400 – 9_100`（仅限不依赖 `@群友` 的指令）

---

## 4. Mention 清洗与统一卡片渲染规范

- **禁止手写 `@` 剥离正则**：
  - 统一调用 `application/mention_utils.py` 里的 `strip_all_mentions(context.text, context.mentions, mentioned_bot=context.mentioned_bot)` 和 `extract_target_mentions(context)`。
  - **原因**：飞书群昵称（如 `@我是奶龙 naiva`）与 `mention.name` 可能不一致，且部分飞书事件不标 `is_bot=True`，手写清洗极易留下半截 `naiva` 导致正则失配，或误把机器人自己当成 `@target`。
- **统一走卡片渲染层**：
  - 纯 Card 2.0 构建函数放在 `domain/<your_mod>.py` 或复用 `application/cards.py` 的 `build_unified_card` / `build_banner_reply_card`。
  - 飞书端带头图横幅（`card_banner`）的卡片，发送 `options` 传 `{}`（**不要传 `reply_to`**），避免顶部出现灰色引用回复栏破坏头图视觉；QQ 端或卡片降级时必须提供完整清晰的 `fallback_text`。
  - 新增头图素材放在 `src/nailong_classifier/assets/card-banner-<name>.png`（推荐 `1200×196` PNG，底部平滑过渡到纯白），并在 `application/cards.py` 的 `MILK_PLAN_BANNERS` 登记 `cache_key`。

---

## 5. 定时任务与队列调度规范

- **定时任务统一走 `CronScheduler`**（`application/cron.py`）：
  - 新增周期推送、节日祝福、榜单播报、定时同步时，封装为 `CronJob(name=..., interval_seconds=..., run=...)` 注册进 `build_default_cron_scheduler()`。
  - 严禁在 `bot.py` 或 Mod 内自行 `asyncio.create_task` 跑裸 `while True` 循环。
  - 每个任务自带异常隔离与 `snapshot()` 指标，单个任务失败不会影响其他任务。
- **高耗时异步任务走 `WorkScheduler` 优先级队列**：
  - 交互命令/卡片回调使用 `WorkPriority.HIGH`，普通后台任务 `WorkPriority.NORMAL`，主动推送/随机掉落使用 `WorkPriority.LOW`（按群公平轮转，防止单个活跃群或低优推送饿死其他群的交互）。
- **多机器人 / 辅助机器人能力**：
  - 辅助能力（独立生图/语音/播报机器人）通过 `runtime.multi_bot_orchestrator` 的 `select_bot` / `dispatch_auxiliary` 调度，保证辅助节点故障隔离，不拖垮主机器人。

---

## 6. 千问（Qwen）AI 调度联动规范

- 在 `ModSpec.ai_cues` 中填写 `ModAITool(cues=..., description=..., example=...)` 即可自动进入 `ModRegistry.export_ai_catalog()`，无需再改 `integrations/mention_chat.py` 或 `deploy/qwen/service.py` 的硬编码文案。
- **注意**：
  - `cues` 选 3–8 个高区分度中文口语词，用于零延迟本地预筛（避免纯闲聊也打千问 `/dispatch`）。
  - `example` 必须是本 Mod 的 `matches()` 能直接命中的标准命令文本，供 `AIModDispatcher.build_synthetic_context()` 合成重路由。
  - 防递归已由 `metadata["ai_dispatched"]` 守卫统一处理，Mod 无需重复判断。

---

## 7. 持久化与测试要求

- SQLite 表结构（`CREATE TABLE IF NOT EXISTS ...`）与事务方法集中在 `src/nailong_classifier/persistence/storage.py`。
- 发放活动奶币统一复用 `milk_plan_wallets.booster_total_cents` + `milk_plan_ledger` 记账，确保与「奶力查询 / 奶家小卖部」实时互通。
- 每个新 Mod 必须新增 `tests/test_<mod>_mod.py`，至少覆盖：
  1. `ModSpec` 注册进 `ModRegistry`、帮助卡自动注入、AI 工具目录导出；
  2. 真实飞书 `@我是奶龙 naiva ... @群友 ...` 与 QQ 纯文本指令解析；
  3. 关键业务逻辑、权限/限次校验与飞书卡片按钮回调。

---

## 8. 验收与快速部署规范（重要！）

上线前按顺序执行：

```bash
uv run python scripts/check_architecture.py
uv run ruff check src/nailong_classifier/application/mods/<your_mod>.py tests/test_<your_mod>_mod.py
uv run python -m pytest tests/test_<your_mod>_mod.py tests/test_mod_architecture.py -q
```

**生产部署一律使用 `./scripts/fast_deploy.sh`**：

```bash
# 标准原子化发布（含自动预检、硬链接增量同步、切换版本、35s 健康检查、核验线上 PID PYTHONPATH）
./scripts/fast_deploy.sh tx

# 若历史未提交文件触发 ruff 行宽报错，确认本次改动已单独通过检查后可跳过预检：
./scripts/fast_deploy.sh --skip-checks tx

# 查看线上当前真实加载版本与 PID：
./scripts/fast_deploy.sh --status tx

# 秒级回滚到上一个版本：
./scripts/fast_deploy.sh --rollback tx

# 同步千问服务（deploy/qwen/service.py）：
./scripts/fast_deploy.sh --qwen <qwen主机>
```

> **切记**：线上 `tx` 通过 `/etc/systemd/system/nailong-bot.service.d/90-voice-client.conf` 的 `PYTHONPATH=/opt/nailong-bot/voice-releases/<release>/src` 加载代码。**严禁**只 `rsync` 到 `/opt/nailong-bot/src` 就重启服务，否则进程依然会加载旧版本！
