from __future__ import annotations

import re
from datetime import datetime, time
from typing import TYPE_CHECKING, Any

from ..domain.abstract_quotes import ABSTRACT_QUOTES
from ..domain.milk_fortune import FORTUNE_FACES
from ..persistence.storage import LOCAL_TIMEZONE

if TYPE_CHECKING:
    from .mods import ModRegistry

HELP_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "奶名": ("奶名", "取名", "赐名", "奶家人"),
    "奶签": ("奶签", "抽签", "奶运", "运势", "收藏", "语录"),
    "识图": ("识图", "图片", "接奶", "图鉴", "怪图", "纠正"),
    "表情": ("表情", "找图", "梗", "百科"),
    "游戏": ("游戏", "猜图", "排行榜", "排行", "积分", "漂流瓶"),
    "创作": ("创作", "奶字", "文字图", "生成器"),
    "语音": ("语音", "说话", "奶龙说", "奶蛙说", "奶娘说"),
    "设置": ("设置", "统计", "日报", "安静", "初始化"),
}


def format_help_message(
    report_time: time,
    *,
    platform: str = "feishu",
    allow_proactive: bool = False,
    speech_enabled: bool = False,
    section: str | None = None,
    mod_registry: ModRegistry | None = None,
    now: datetime | None = None,
) -> str:
    """默认展示分类目录，指定分类时只展示对应命令。"""
    del allow_proactive
    qq = platform == "qq"
    intro = (
        "奶蛙玩法\nQQ群里先 @我，私聊直接发。"
        if qq
        else "奶龙玩法\n群聊先 @我，私聊直接发。"
    )
    image_note = (
        "发图或回复图片时 @机器人。识别后会显示结果；QQ 表情需要先保存成图片。"
        if qq
        else "群里直接发图或表情。识别为奶龙或奶蛙后，机器人会接一张同类奶图。"
    )
    family_note = (
        "发送「接奶」或「奶家人」，随机领一张奶图。"
        if qq
        else "@我和群友：查看奶名；给 @群友 求赐名：替对方随机换名。"
    )
    report_note = (
        "仅支持手动查询，不自动播报。"
        if qq
        else f"每天 {report_time.strftime('%H:%M')} 自动播报。"
    )
    generator_note = "QQ 返回静态 PNG。" if qq else "飞书支持动态 GIF。"
    avatar_note = (
        "奶龙化 / 奶蛙化\n"
        "发送图片时附带指令，或回复一张图片发送指令，生成对应头像框。"
        if qq
        else "奶龙化 @群友 / 奶蛙化 @群友\n"
        "自动读取群友头像并套入对应头像框；不 @群友时处理自己的头像。"
    )
    video_note = "视频还需要通过 QQ 审核。" if qq else ""
    speech_section = (
        "奶龙说 你好 / 奶蛙说 你好 / 奶娘说 你好：用对应声音读出台词，最多 200 字。\n"
        "奶蛙大笑：直接播放奶蛙笑声。"
        if speech_enabled
        else "当前未启用语音功能。"
    )
    sections = {
        "奶名": (
            "取奶名 奶狗\n"
            "把「奶狗」换成你想要的名字。自选奶名每 7 天可以成功一次。\n\n"
            "求赐名\n"
            "随机换一个奶名，不限次数。\n\n"
            f"{'接奶 / 奶家人' if qq else '查看群友奶名'}\n"
            f"{family_note}"
            "\n\n奶家人配对\n"
            "从本群已登记成员里抽一位搭子，返回对方头像、双方奶名和今日默契度。当天固定。\n"
            "配对换一个：每天可成功换一次。\n\n"
            "奶CP榜 / 我的奶族谱 / 我和 @群友 缘分\n"
            "查看本群奶家人关系网、个人常配搭子与双人历史缘分。"
        ),
        "奶签": (
            "今日奶运\n"
            "抽取今天的奶签，并附一条今日语录。同一天结果不变，第二天零点更新。\n\n"
            "语录 / 语录 关键词\n"
            f"从 {len(ABSTRACT_QUOTES)} 条语录档案或梗Wiki人物语录中随机抽取。\n\n"
            "黑flux / 黑flux 主题\n"
            "随机来一句奶龙毒舌黑 Flux 吐槽；可指定 身份 / 误报 / 重复 / 范围，"
            "或发「黑flux 列表」。\n\n"
            "奶签收藏册\n"
            f"查看已经抽到的签面、套装和连签徽章。签面共 {len(FORTUNE_FACES)} 张。\n\n"
            "奶签历史 2\n"
            "查看历史奶签；末尾数字是页码。\n\n"
            "奶签详情 2026-11-04\n"
            "查看指定日期收藏的奶签，日期按「年-月-日」填写。"
        ),
        "识图": (
            f"{'识图与接奶' if qq else '自动接奶'}\n"
            f"{image_note}\n\n"
            "@我识图\n"
            "发图时 @机器人，或者回复一张图再 @机器人。机器人会返回分类、奶含量和稀有度。\n\n"
            "随机奶图 / 来张奶图\n"
            "随机领取一张奶龙或奶蛙图片。\n\n"
            "标怪图 / 取消怪图\n"
            "先回复一张已识别的图片，再发送对应指令，把它加入或移出怪图池。\n\n"
            "纠正为奶龙 / 纠正为奶蛙 / 纠正为其他\n"
            "先回复原图，再发送正确分类。\n\n"
            "奶龙图鉴\n"
            "查看最近收录的奶图。\n\n"
            "HDR奶图\n"
            "获取一张静态高亮奶图。亮度效果取决于客户端和屏幕。\n\n"
            "#奶龙 / #奶蛙 / #话题\n"
            f"@机器人后发送话题。搜到抖音视频后返回链接。{video_note}"
        ),
        "表情": (
            "找图 一只很无语的奶蛙\n"
            "按角色、情绪和场景搜索，优先返回最贴合的一张图。\n\n"
            "换一张 / 更阴阳怪气一点\n"
            "15 分钟内继续找图，同一轮不重复；调整语气时保留原话题。\n\n"
            "收藏这张 / 我的表情 / 发表情 12\n"
            "收藏最近的找图结果或回复的图片，按收藏编号重发。\n\n"
            "不贴切 / 取消收藏 12\n"
            "排除当前查询下不合适的结果，或移除收藏；只影响你在当前聊天的记录。\n\n"
            "表情信息\n"
            "回复一张已收录图片，查看 Aily 或人工生成的描述。\n\n"
            "标注表情 一只奶蛙翻白眼\n"
            "回复图片后修改描述，后续搜索立即生效。\n\n"
            + (
                ""
                if qq
                else "自动打标\n"
                "新收录的飞书图片会自动调用 Aily 生成描述，无需额外指令。\n\n"
                "表情标注台\n"
                "打开 Web 图库和多维表格审核台，查看全部素材与标注状态。\n\n"
            )
            + "查梗 关键词 / 热梗\n"
            "查询本地梗百科缓存；未命中时再查询公开百科。\n\n"
            "补全表情描述 / 刷新梗库\n"
            "补齐旧图库描述，或立即更新梗和人物语录。"
        ),
        "游戏": (
            "奶家族盲盒 / 奶家族图鉴 / 图鉴榜 / 送盲盒 @群友 奶水豚\n"
            "随机抽 109 位奶家族角色（标记首次解锁与全群首发），查看个人图鉴收集墙，"
            "重复款可送给群友。\n\n"
            "结奶亲 @群友 / 断奶亲 / 私聊发「孵奶蛋」\n"
            "1v1 双向自由结奶亲，每满 24 小时机器人自动私聊送神秘奶蛋，"
            "敲开后双亲同步解锁 108 位奶家族新成员（不打扰群聊）。\n\n"
            "猜剪影 / 公布剪影答案 / 剪影榜\n"
            "把奶家族立绘变成纯黑剪影抢答角色名，答对加分并解锁该角色图鉴。\n\n"
            "大乱斗 @群友 / 抢鸡腿 @群友 / 鸡腿榜\n"
            "派出你的奶家族角色进行 3 回合抽象技能对决，赢取虚拟鸡腿冲击群富豪榜。\n\n"
            "猜图\n"
            + (
                "开始一局盲盒猜图。群里 @我后发「奶龙」「奶蛙」或「其他」抢答。\n\n"
                if qq
                else "开始一局盲盒猜图。直接发送「奶龙」「奶蛙」或「其他」抢答。\n\n"
            )
            + "公布答案\n"
            "结束当前回合并显示正确答案。\n\n"
            "猜图榜\n"
            "查看本群猜图积分排行。\n\n"
            + "奶龙猎人榜\n"
            "查看奶图首发收录排行。"
            + (
                "\n\n扔漂流瓶 加一句话\n"
                "把这句话匿名扔进瓶池，等别人随机捡到。\n"
                "发「找漂流瓶」，点「拾取漂流瓶」打开，也可以在卡片里留言。\n"
                "私聊发「我的漂流瓶」查看自己扔出的瓶子和留言。\n"
                "私聊偶尔会收到漂流瓶，可以发「取消订阅漂流瓶」关闭。"
                if not qq
                else "\n\n扔漂流瓶 加一句话\n"
                "把一句话扔进瓶子里，等别人捡到。\n"
                "发「找漂流瓶」捞瓶，按提示发「拾取漂流瓶 编号」打开并留言。\n"
                "在原会话发「我的漂流瓶」查看状态和留言。"
            )
        ),
        "创作": (
            "入典 / 记小本本 / 随机入典 / 入典榜\n"
            "回复群友发言发「入典」（或直接发「入典 @群友 原话」），"
            "生成带印章与奶龙锐评的典中典海报；发「随机入典」随时翻群聊黑历史。\n\n"
            "随机梗图 / 奶龙梗图 / 奶蛙梗图\n"
            "随机挑一张真实奶图配上简短搞笑文案，直接生成表情包梗图；"
            "也可发「配字 你的文案」或回复图片发「配梗」。\n\n"
            "奶峰生成器 鸡腿拿来！\n"
            "制作奶龙文字图（加 `--底图 奶图` 可叠在真实奶图上；"
            "直接发「奶峰生成器」会随机出一张奶图梗图）。\n\n"
            "奶蛙字 笑得肚子疼\n"
            "制作奶蛙文字图。把「笑得肚子疼」换成你要写的内容。\n\n"
            f"{avatar_note}\n\n"
            "奶峰生成器 帮助\n"
            f"查看配色、底图、头像、动作等高级参数。文字最多 60 字、四行。{generator_note}\n\n"
            "像素奶图 / 回复图片 像素化\n"
            "把回复的图片或随机奶图转成彩色像素字符消息（可加列数，如「像素化 24」）。\n\n"
            "高斯泼溅 / 回复图片 伪3d / 高斯点云\n"
            "把回复的图片或随机奶图转成伪 3D 高斯泼溅效果"
            f"（默认保留完整表情并叠加粒子光晕，加「点云」生成纯点云版；{generator_note}）。"
            + (
                ""
                if qq
                else "\n\n奶蛙大赛 / 推广活动 / 创作灵感 / 登记作品 / 冠名播放\n"
                "查看第一届奶蛙创作大赛赛道与倒计时、抽脑洞选题、登记作品上墙，优质作品支持群内冠名播放与定时轮播。"
            )
        ),
        "语音": (
            "奶龙说 你好\n"
            "把「你好」换成台词，用奶龙声音朗读。\n\n"
            "奶蛙说 你好\n"
            "把「你好」换成台词，用奶蛙声音朗读。\n\n"
            "奶娘说 你好\n"
            "把「你好」换成台词，用奶娘声音朗读。\n\n"
            "语音冷暴力 / 语音夸夸 / 语音喊人 @群友 事由\n"
            "可用奶龙/奶蛙/奶娘语音阴阳冷暴力、花式夸夸或催群友干活。\n\n"
            "奶图配音\n"
            "随机发一张奶图并配对应角色语音（也可回复指定图片配音，或指定奶龙配音/奶蛙配音）。\n\n"
            "奶蛙大笑\n"
            "直接播放奶蛙笑声。台词最多 200 字。"
            if speech_enabled
            else speech_section
        ),
        "设置": (
            "今日含奶量\n"
            f"查看本群今天的识图和收录统计。{report_note}\n\n"
            "安静一点\n"
            "关闭本群的随机奶图和抖音视频主动推送。\n\n"
            "开始说话\n"
            "恢复本群的主动推送。\n\n"
            "初始化\n"
            "登记当前群成员，并扫描近期历史消息里的表情包。"
        ),
    }
    if section in sections:
        section_body = sections[section]
        if mod_registry is not None and not (section == "语音" and not speech_enabled):
            active_now = now or datetime.now(LOCAL_TIMEZONE)
            if qq and section == "创作":
                mod_blocks: list[str] = []
                for mod in mod_registry.active_mods(now=active_now):
                    if mod.spec.mod_id == "contest":
                        continue
                    for entry in mod.spec.help_entries:
                        if entry.section == section:
                            mod_blocks.append(f"{entry.command}\n{entry.summary}")
                mod_help = "\n\n".join(mod_blocks)
            else:
                mod_help = mod_registry.help_text_for_section(
                    section,
                    now=active_now,
                )
            if mod_help:
                section_body = f"{mod_help}\n\n{section_body}" if section_body else mod_help
        footer = (
            "\n\n输入 / 可从指令面板一键点选，或发送「help」返回目录。"
            if qq
            else ""
        )
        return f"{intro}\n\n{section}\n\n{section_body}{footer}"
    categories = " / ".join(HELP_SECTION_ALIASES)
    if qq:
        quick_lines = [
            "快捷入口",
            "每日抽签：/今日奶运 · /奶家族盲盒 · /猜图",
            "发图配对：/随机梗图 · /随机奶图 · /奶家人配对",
        ]
        if speech_enabled:
            quick_lines.append("奶家语音：/奶蛙大笑 · /奶图配音 · 奶蛙说 你好")
        quick_block = "\n".join(quick_lines)
        return (
            f"{intro}\n\n"
            f"{quick_block}\n\n"
            f"选择分类\n{categories}\n\n"
            "输入 / 可直接从指令面板点选；发送「help 奶名」「help 语音」查看详细玩法。"
        )
    return (
        f"{intro}\n\n"
        f"选择分类\n{categories}\n\n"
        "点击下方分类按钮查看详情。"
    )


def build_qq_help_buttons(
    section: str | None = None,
    *,
    speech_enabled: bool = False,
) -> tuple[tuple[tuple[str, str, bool], ...], ...]:
    """为 QQ 帮助目录与各分类页生成指令按钮（满足 QQ 每行最多 5 个、最多 5 行限制）。"""
    all_sections = tuple(HELP_SECTION_ALIASES)
    if section not in HELP_SECTION_ALIASES:
        return (
            tuple((name, f"help {name}", True) for name in all_sections[:4]),
            tuple((name, f"help {name}", True) for name in all_sections[4:8]),
            (
                ("今日奶运", "今日奶运", True),
                ("随机奶图", "随机奶图", True),
                ("奶家族盲盒", "奶家族盲盒", True),
                ("找漂流瓶", "找漂流瓶", True),
            ),
        )
    section_rows: dict[str, tuple[tuple[tuple[str, str, bool], ...], ...]] = {
        "奶名": (
            (
                ("求赐名", "求赐名", True),
                ("奶家人配对", "奶家人配对", True),
                ("接奶", "接奶", True),
            ),
            (
                ("取奶名…", "取奶名 ", False),
                ("奶CP榜", "奶CP榜", True),
                ("我的奶族谱", "我的奶族谱", True),
            ),
        ),
        "奶签": (
            (
                ("今日奶运", "今日奶运", True),
                ("奶签收藏册", "奶签收藏册", True),
                ("奶签历史", "奶签历史", True),
            ),
            (("随机语录", "语录", True), ("搜语录…", "语录 ", False)),
        ),
        "识图": (
            (
                ("随机奶图", "随机奶图", True),
                ("奶龙图鉴", "奶龙图鉴", True),
                ("HDR奶图", "HDR奶图", True),
            ),
            (("搜#奶龙", "#奶龙", True), ("搜#奶蛙", "#奶蛙", True)),
        ),
        "表情": (
            (("找图…", "找图 ", False), ("换一张", "换一张", True), ("我的表情", "我的表情", True)),
            (("热梗", "热梗", True), ("查梗…", "查梗 ", False)),
        ),
        "游戏": (
            (
                ("猜图", "猜图", True),
                ("猜图榜", "猜图榜", True),
                ("奶家族盲盒", "奶家族盲盒", True),
                ("奶龙猎人榜", "奶龙猎人榜", True),
            ),
            (
                ("找漂流瓶", "找漂流瓶", True),
                ("扔漂流瓶…", "扔漂流瓶 ", False),
                ("我的漂流瓶", "我的漂流瓶", True),
            ),
        ),
        "创作": (
            (
                ("随机梗图", "随机梗图", True),
                ("奶蛙梗图", "奶蛙梗图", True),
                ("奶峰生成器…", "奶峰生成器 ", False),
                ("配字…", "配字 ", False),
            ),
            (
                ("奶蛙字…", "奶蛙字 ", False),
                ("高斯泼溅", "高斯泼溅", True),
                ("像素奶图", "像素奶图", True),
            ),
        ),
        "语音": (
            (
                (("奶蛙大笑", "奶蛙大笑", True), ("奶图配音", "奶图配音", True)),
                (
                    ("奶龙说…", "奶龙说 ", False),
                    ("奶蛙说…", "奶蛙说 ", False),
                    ("奶娘说…", "奶娘说 ", False),
                ),
            )
            if speech_enabled
            else ((("奶蛙大笑", "奶蛙大笑", True),),)
        ),
        "设置": (
            (
                ("今日含奶量", "今日含奶量", True),
                ("安静一点", "安静一点", True),
                ("开始说话", "开始说话", True),
            ),
        ),
    }
    index = all_sections.index(section)
    others = [name for name in (*all_sections[index + 1 :], *all_sections[:index])][:3]
    nav_row = (("返回目录", "help", True), *((name, f"help {name}", True) for name in others))
    return (*section_rows[section], nav_row)


def _help_navigation(selected: str | None) -> list[dict[str, Any]]:
    labels = ("全部", *HELP_SECTION_ALIASES)
    rows: list[dict[str, Any]] = []
    for start in range(0, len(labels), 3):
        columns = []
        for label in labels[start : start + 3]:
            section = None if label == "全部" else label
            active = selected == section
            columns.append({
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "elements": [{
                    "tag": "button",
                    "type": "primary" if active else "default",
                    "size": "medium",
                    "width": "fill",
                    "text": {
                        "tag": "plain_text",
                        "content": label,
                        "text_align": "center",
                    },
                    "behaviors": [{
                        "type": "callback",
                        "value": {"action": "help_section", "section": section or ""},
                    }],
                }],
            })
        rows.append({
            "tag": "column_set",
            "flex_mode": "trisect",
            "horizontal_spacing": "8px",
            "columns": columns,
        })
    return rows


def build_help_card(text: str, *, section: str | None = None) -> dict[str, Any]:
    """帮助卡通过分类按钮切换内容，减少命令输入。"""
    navigation = _help_navigation(section)
    elements = list(navigation) if section else []
    for index, paragraph in enumerate(text.split("\n\n")):
        lines = paragraph.splitlines()
        if index and lines:
            lines[0] = f"**{lines[0]}**"
        content = "\n".join(lines)
        content = re.sub(r"^([^：\n]{1,32})：", r"**\1**：", content, flags=re.MULTILINE)
        elements.append({"tag": "markdown", "content": content})
    if not section:
        elements.extend(navigation)
    return {
        "schema": "2.0",
        "config": {"enable_forward": True, "summary": {"content": "奶龙玩法"}},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": f"奶龙玩法 · {section}" if section else "奶龙玩法",
            },
            "template": "yellow",
        },
        "body": {"vertical_spacing": "12px", "elements": elements},
    }


__all__ = [
    "HELP_SECTION_ALIASES",
    "_help_navigation",
    "build_help_card",
    "build_qq_help_buttons",
    "format_help_message",
]
