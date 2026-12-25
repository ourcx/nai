"""第一届奶蛙创作大赛（活动推广、阶段计算、作品展示卡片、灵感生成与拉票）。"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import date
from html import escape
from typing import Any

CONTEST_TITLE = "奶家人集合，创造一个专属于你的奶蛙吧！"
CONTEST_DOC_URL = "https://bytedance.larkoffice.com/wiki/LVGWwdrGfiLfOokky0Kcoi7snAb"

SUBMISSION_START = date(2026, 11, 30)
SUBMISSION_END = date(2026, 12, 11)
VOTING_START = date(2026, 12, 12)
VOTING_END = date(2026, 12, 20)
AWARDS_DATE = date(2026, 12, 25)

PROMO_COPY_LAUNCH = (
    "奶家人，周末即将来临，停止内耗，开始奶耗！🐸\n"
    "奶蛙创作大赛第一届雷霆登场：美图、视频、漫画、小游戏、机器人，五个赛道，主打一个万物皆可奶蛙化。\n"
    "11月30日—12月11日，带上你的脑洞来投稿！群友投票+精神鼓掌，群主自掏腰包。\n"
    "别藏了，你的抽象值得被更多人看豆 😆"
)


@dataclass(frozen=True)
class ContestTrack:
    key: str
    name: str
    short_name: str
    aliases: tuple[str, ...]
    form_desc: str
    spec_hint: str
    doc_url: str

    @property
    def wiki_token(self) -> str:
        return self.doc_url.rstrip("/").rsplit("/", 1)[-1]


CONTEST_TRACKS: tuple[ContestTrack, ...] = (
    ContestTrack(
        key="gallery",
        name="奶蛙美术馆",
        short_name="美图",
        aliases=("美术馆", "奶蛙美术馆", "美图", "图片", "插画", "海报"),
        form_desc="插画、海报、摄影、3D渲染、拼贴、艺术化图片",
        spec_hint="1–4张 JPG/PNG，建议长边≥2000px",
        doc_url="https://bytedance.larkoffice.com/wiki/XOTjwYbc3iGya2ktOQGc3MRYnsA",
    ),
    ContestTrack(
        key="cinema",
        name="奶蛙放映厅",
        short_name="视频",
        aliases=("放映厅", "奶蛙放映厅", "视频", "短剧", "动画", "mv"),
        form_desc="动画、实拍、定格、音乐短片、配音短剧（奶蛙参与主情节）",
        spec_hint="5秒起 MP4，横竖屏均可，有对白需配字幕",
        doc_url="https://bytedance.larkoffice.com/wiki/BD4SwWMNHiZvfLke2mFcRzixnVg",
    ),
    ContestTrack(
        key="comics",
        name="奶蛙漫画社",
        short_name="漫画",
        aliases=("漫画社", "奶蛙漫画社", "漫画", "四格", "条漫"),
        form_desc="四格漫画、条漫、分页漫画集，小故事情节完整",
        spec_hint="1–4篇短篇，JPG/PNG或整合PDF",
        doc_url="https://bytedance.larkoffice.com/wiki/BcFvwD1mHiJDHPkl0UVcPmsjnKh",
    ),
    ContestTrack(
        key="arcade",
        name="奶蛙游戏厅",
        short_name="小游戏",
        aliases=("游戏厅", "奶蛙游戏厅", "小游戏", "游戏", "h5"),
        form_desc="网页游戏、H5、小程序或桌面小游戏，需实际可玩",
        spec_hint="可访问链接或可复现程序，至少1个完整可玩关卡",
        doc_url="https://bytedance.larkoffice.com/wiki/QnjdwyDzviiAUYkhlrQcw1oknue",
    ),
    ContestTrack(
        key="workshop",
        name="奶蛙造物局",
        short_name="机器人",
        aliases=("造物局", "奶蛙造物局", "机器人", "agent", "bot"),
        form_desc="具有奶蛙人格/形象的聊天机器人、互动Agent、网页机器人",
        spec_hint="可运行的网页链接或飞书机器人",
        doc_url="https://bytedance.larkoffice.com/wiki/WmvFw0nZWiWJqvkqWZlcXZ2yn5d",
    ),
)

TRACK_BY_KEY: dict[str, ContestTrack] = {t.key: t for t in CONTEST_TRACKS}


@dataclass(frozen=True)
class ContestDocumentWork:
    document_id: str
    anchor: str
    title: str
    author_name: str
    author_open_id: str | None
    summary: str
    link_url: str | None
    image_tokens: tuple[str, ...]


@dataclass(frozen=True)
class SampleWork:
    track_key: str
    title: str
    author_name: str
    summary: str
    link_url: str = CONTEST_DOC_URL


OFFICIAL_SAMPLE_WORKS: tuple[SampleWork, ...] = (
    SampleWork(
        track_key="gallery",
        title="奶蛙的四季小屋",
        author_name="官方示例",
        summary="春收集花瓣、夏荷叶听雨、秋给落叶写信、冬热牛奶与雪——四联艺术图示例。",
    ),
    SampleWork(
        track_key="cinema",
        title="奶蛙上班第一天",
        author_name="官方示例",
        summary="奶蛙入职第一天的抽象日常短片，展示放映厅赛道成片节奏。",
    ),
    SampleWork(
        track_key="comics",
        title="《奶蛙今天也没弄懂人类》",
        author_name="官方示例",
        summary="包含减肥、已读不回、早点睡三篇连载四格，主打打工人共鸣。",
    ),
    SampleWork(
        track_key="arcade",
        title="疯狂奶汉（可玩网页小游戏）",
        author_name="官方示例",
        summary="点开即玩的奶蛙主题网页小游戏，可直接体验游戏厅赛道标准。",
        link_url="https://crazymilkhan.aime-site.bytedance.net/",
    ),
    SampleWork(
        track_key="workshop",
        title="奶蛙午饭决策员",
        author_name="官方示例",
        summary="按预算、口味与忌口推荐午饭的奶蛙互动机器人，解决每天中午吃什么难题。",
    ),
)


_INSPIRATION_BANK: dict[str, tuple[tuple[str, str], ...]] = {
    "gallery": (
        ("《最后的鸡腿晚餐》", "把世界名画里的主角全替换成奶蛙和奶龙，桌面摆满鸡腿和荷叶。"),
        ("《赛博荷塘 2077》", "霓虹雨夜的赛博朋克街头，一只戴墨镜的奶蛙在霓虹招牌下蹲点。"),
        ("《工位浮世绘》", "日式浮世绘海浪风格，奶蛙踩着键盘冲浪躲避需求瀑布。"),
        ("《奶蛙博物馆藏品》", "把奶蛙做成青铜器/兵马俑/搪瓷杯联名海报，一本正经地抽象。"),
    ),
    "cinema": (
        ("《需求评审里的奶蛙》", "用配音短剧还原奶蛙听完“这个很简单吧”之后的 10 秒心理活动。"),
        ("《奶蛙早八生存实录》", "15 秒快剪：闹钟响、抢咖啡、打卡压哨、工位秒睡，全程奶蛙配音。"),
        ("《荷塘新闻联播》", "奶蛙一本正经播报群里本周抽象大事，自带字幕和神反转结尾。"),
        ("《奶蛙版鬼畜神曲》", "用奶蛙大笑和经典台词剪一段 20 秒洗脑节奏短片。"),
    ),
    "comics": (
        ("《周一的奶蛙没有灵魂》", "四格漫画：周日晚豪言壮志早睡 → 周一早八被现实拍平。"),
        ("《奶蛙与豆包的扩写大战》", "奶蛙只说了一个“瓜”，豆包当场帮它扩写成 800 字年度复盘。"),
        ("《奶龙鸡腿失踪悬案》", "三篇连载小侦探条漫，最后发现鸡腿是奶蛙藏在荷叶底下的。"),
        ("《已读不回的正确解释》", "四格反转：表面高冷已读不回，实际在厕所疯狂挑表情包。"),
    ),
    "arcade": (
        (
            "《接住掉落的鸡腿》",
            "H5 休闲小游戏：左右移动奶蛙接鸡腿、躲避“临时加需求”炸弹，60 秒冲榜。",
        ),
        ("《找不同：混进来的豆包》", "3×3 到 6×6 限时找出混在奶蛙堆里的豆包/奶龙，越往后越抽象。"),
        ("《奶蛙跳荷叶》", "蓄力跳一跳玩法，跳到特殊荷叶触发奶蛙大笑和双倍积分。"),
        ("《工位摸鱼节奏大师》", "跟着奶蛙节拍敲键盘，老板巡视时一键切回假装开会界面。"),
    ),
    "workshop": (
        ("《奶蛙摸鱼计时器 Bot》", "输入下班时间，奶蛙每小时用不同抽象姿势播报还剩几分钟解放。"),
        (
            "《奶蛙甩锅话术生成器》",
            "输入遇到的锅，奶蛙帮你一键生成高情商、阴阳怪气、发疯三版回复。",
        ),
        ("《奶蛙夸夸能量站》", "随时输入今天受的委屈，奶蛙立刻用极度夸张的荷塘彩虹屁把你哄好。"),
        (
            "《奶蛙今日穿搭/咖啡决策官》",
            "结合天气和心情，由奶蛙给出今天喝什么、穿什么、怎么摆烂的建议。",
        ),
    ),
}


def resolve_track(raw: str | None) -> ContestTrack | None:
    if not raw:
        return None
    cleaned = raw.strip().casefold()
    if not cleaned:
        return None
    for track in CONTEST_TRACKS:
        if cleaned == track.key or cleaned == track.name.casefold():
            return track
        if any(cleaned == alias.casefold() for alias in track.aliases):
            return track
    for track in CONTEST_TRACKS:
        if any(alias.casefold() in cleaned for alias in track.aliases):
            return track
    return None


@dataclass(frozen=True)
class ContestPhase:
    key: str
    title: str
    badge: str
    countdown_text: str
    cta_text: str
    active: bool


def get_contest_phase(today: date) -> ContestPhase:
    if today < SUBMISSION_START:
        days = (SUBMISSION_START - today).days
        return ContestPhase(
            key="preheat",
            title="火热预热中",
            badge="预热期",
            countdown_text=f"距离 11月30日 正式开赛还有 {days} 天",
            cta_text="周末正好酝酿脑洞，11月30日一开闸就能抢占首波曝光！",
            active=True,
        )
    if today <= SUBMISSION_END:
        left = (SUBMISSION_END - today).days
        countdown = (
            "今天就是投稿截止日！抓紧最后冲刺"
            if left == 0
            else f"投稿进行中，距 12月11日 截稿还剩 {left} 天"
        )
        return ContestPhase(
            key="submission",
            title="作品火热征集中",
            badge="投稿期",
            countdown_text=countdown,
            cta_text="任选最多两个赛道，投稿后作品会自动加入群内展播。",
            active=True,
        )
    if today <= VOTING_END:
        left = (VOTING_END - today).days
        countdown = (
            "今天是投票最后一天！还没投的奶家人快冲"
            if left == 0
            else f"大众投票进行中，距 12月20日 截票还剩 {left} 天"
        )
        return ContestPhase(
            key="voting",
            title="全员实名投票中",
            badge="投票期",
            countdown_text=countdown,
            cta_text="快去看看五个赛道的神仙作品，为你心里的抽象之王投上一票！",
            active=True,
        )
    if today < AWARDS_DATE:
        days = (AWARDS_DATE - today).days
        return ContestPhase(
            key="review",
            title="核验计票中",
            badge="待开奖",
            countdown_text=f"距离 12月25日 获奖公布还有 {days} 天",
            cta_text="投票已收官，正在核验原创材料与最终计票，敬请期待圣诞开奖！",
            active=True,
        )
    if today == AWARDS_DATE:
        return ContestPhase(
            key="awards",
            title="今日公布获奖名单！",
            badge="颁奖日",
            countdown_text="12月25日 颁奖时刻到啦 🎉",
            cta_text="恭喜各位获奖奶家人！快去活动主文档围观全部获奖佳作与奶运儿！",
            active=True,
        )
    return ContestPhase(
        key="ended",
        title="第一届圆满收官",
        badge="已收官",
        countdown_text="第一届奶蛙创作大赛已圆满结束",
        cta_text="随时可以发送「作品列表」或「展示作品」回顾大家的精彩创作！",
        active=False,
    )


def build_contest_overview_card(
    today: date,
    *,
    entry_count: int = 0,
    track_counts: dict[str, int] | None = None,
    submission_counts: dict[str, int] | None = None,
) -> tuple[dict[str, Any], str]:
    phase = get_contest_phase(today)
    counts = (track_counts or {}) if submission_counts is None else submission_counts
    count_label = "已登记" if submission_counts is None else "已投稿"
    track_lines: list[str] = []
    plain_track_lines: list[str] = []
    for t in CONTEST_TRACKS:
        cnt = counts.get(t.key, 0)
        suffix = f"（{count_label} {cnt} 件）" if cnt else ""
        track_lines.append(
            f"• **{t.name}**{suffix}：{t.form_desc}｜[投稿通道]({t.doc_url})"
        )
        plain_track_lines.append(f"- {t.name}{suffix}：{t.form_desc}")

    submission_summary = (
        f"赛道投稿：共 {sum(submission_counts.values())} 件\n"
        if submission_counts is not None else ""
    )
    summary_md = (
        f"**阶段**：{phase.badge} · {phase.countdown_text}\n"
        f"**时间**：投稿 11/30–12/11 ｜ 投票 12/12–12/20 ｜ 开奖 12/25\n"
        "**规则**：每人最多投 2 个赛道（每赛道 1 件原创），"
        "各赛道票数 Top 2 获奖 + 群主亲选「奶运儿」\n"
        f"{submission_summary}"
        f"**群内可展播作品**：{entry_count} 件\n\n"
        f"{phase.cta_text}"
    )

    helper_md = (
        "**🤖 机器人大赛玩法**\n"
        "• `创作灵感` / `创作灵感 漫画` — 卡壳了？一键抽脑洞选题\n"
        "• `登记作品 美术馆 作品名 简介`（也可回复图片绑封面）— 在群里投稿\n"
        "• `标优质 编号` / `冠名播放 编号` — 优先随机展播或点播作品\n"
        "• `展示作品` / `作品列表` — 查看赛道投稿与群内作品\n"
        "• `打call 编号` / `帮我拉票 编号` — 给喜欢的作品应援、生成拉票文案"
    )

    card: dict[str, Any] = {
        "schema": "2.0",
        "config": {"width_mode": "default"},
        "header": {
            "template": "yellow",
            "title": {
                "tag": "plain_text",
                "content": f"🐸 第一届奶蛙创作大赛 · {phase.title}",
            },
            "subtitle": {
                "tag": "plain_text",
                "content": "停止内耗，开始奶耗！万物皆可奶蛙化",
            },
        },
        "body": {
            "elements": [
                {"tag": "markdown", "content": summary_md},
                {"tag": "hr"},
                {"tag": "markdown", "content": "**🎨 五大创作赛道**\n" + "\n".join(track_lines)},
                {"tag": "hr"},
                {"tag": "markdown", "content": helper_md},
                {
                    "tag": "markdown",
                    "content": f"👉 [打开活动总文档查看完整规则、示例与奖品]({CONTEST_DOC_URL})",
                },
            ]
        },
    }

    plain = (
        f"🐸 第一届奶蛙创作大赛 · {phase.title}\n"
        f"{phase.countdown_text}\n"
        f"时间：投稿 11/30-12/11 | 投票 12/12-12/20 | 开奖 12/25\n"
        f"{submission_summary}"
        f"群内可展播作品：{entry_count} 件\n\n"
        + "\n".join(plain_track_lines)
        + f"\n\n活动文档：{CONTEST_DOC_URL}\n"
        + "试试发送：创作灵感 / 展示作品 / 作品列表 / 登记作品"
    )
    return card, plain


def build_promo_card(
    today: date,
    *,
    entry_count: int | None = 0,
    submission_count: int | None = None,
    mention_all: bool = False,
    custom_note: str | None = None,
) -> tuple[dict[str, Any], str]:
    phase = get_contest_phase(today)
    prefix = "<at id=all></at> " if mention_all else ""
    submission_status = ""

    if phase.key == "preheat":
        body = f"{prefix}{PROMO_COPY_LAUNCH}"
    elif phase.key == "submission":
        if submission_count is not None:
            submission_status = f"赛道投稿已收到 **{submission_count}** 件作品。"
        elif entry_count is not None:
            submission_status = f"机器人展播墙已登记 **{entry_count}** 件作品。"
        else:
            submission_status = "投稿数暂不可用，已投稿的作品可在各赛道文档查看。"
        body = (
            f"{prefix}🐸 **停止内耗，开始奶耗！** {phase.countdown_text}\n"
            "美图、视频、漫画、小游戏、机器人五大赛道全面开放，群友投票+精神鼓掌，群主自掏腰包！\n"
            f"{submission_status} "
            "别藏了，你的抽象值得被更多人看豆 😆"
        )
    elif phase.key == "voting":
        body = (
            f"{prefix}🗳️ **奶蛙创作大赛投票冲刺！** {phase.countdown_text}\n"
            "五大赛道神仙打架，快去围观作品并投出你宝贵的实名一票，决定谁抱走群主自费大奖！"
        )
    else:
        body = (
            f"{prefix}🐸 **奶蛙创作大赛 · {phase.title}**\n"
            f"{phase.countdown_text}\n{phase.cta_text}"
        )

    if custom_note:
        body = f"{body}\n\n{custom_note}"

    card: dict[str, Any] = {
        "schema": "2.0",
        "config": {"width_mode": "default"},
        "header": {
            "template": "orange",
            "title": {
                "tag": "plain_text",
                "content": f"📣 奶蛙创作大赛播报 · {phase.badge}",
            },
        },
        "body": {
            "elements": [
                {"tag": "markdown", "content": body},
                {
                    "tag": "markdown",
                    "content": (
                        f"📄 [{CONTEST_TITLE}]({CONTEST_DOC_URL})\n"
                        "<font color='grey'>"
                        "发送「奶蛙大赛」看全部赛道｜「创作灵感」抽脑洞｜「展示作品」看展播"
                        "</font>"
                    ),
                },
            ]
        },
    }

    plain_submission_status = (
        submission_status.replace("**", "") + "\n" if submission_status else ""
    )
    plain = (
        f"📣 奶蛙创作大赛播报（{phase.badge}）\n"
        f"{PROMO_COPY_LAUNCH if phase.key == 'preheat' else phase.countdown_text}\n"
        f"{plain_submission_status}"
        f"活动文档：{CONTEST_DOC_URL}"
    )
    return card, plain


def build_work_showcase_card(
    *,
    entry_id: int | None,
    track_key: str,
    title: str,
    author_name: str,
    summary: str,
    link_url: str | None,
    cheer_count: int = 0,
    is_sample: bool = False,
    featured: bool = False,
    banner_reason: str = "精选作品展播",
    document_url: str | None = None,
    image_keys: tuple[str, ...] = (),
) -> tuple[dict[str, Any], str]:
    track = TRACK_BY_KEY.get(track_key, CONTEST_TRACKS[0])
    target_url = document_url or link_url or track.doc_url
    title_md = escape(title).replace("*", r"\*")
    author_md = escape(author_name).replace("*", r"\*")

    if is_sample:
        header_title = f"✨ 奶蛙大赛 · {banner_reason}"
        tag_text = "官方示例 · 激发灵感"
        template = "wathet"
        author_line = f"**赛道**：{track.name}（{track.short_name}）　｜　**来源**：{author_md}"
    elif featured:
        header_title = f"🏆 优质作品冠名播放 · 由「{author_name}」呈现"
        tag_text = f"👑 优质精选 #{entry_id} · {track.name} · 热度 {cheer_count} 🔥"
        template = "orange"
        author_line = (
            f"👑 **冠名作者**：**{author_md}**　｜　**赛道**：{track.name}（{track.short_name}）"
        )
    else:
        header_title = f"🎬 奶蛙大赛冠名展播 · {author_name} 的作品"
        tag_text = (
            f"编号 #{entry_id} · {track.name} · 热度 {cheer_count} 🔥"
            if entry_id is not None
            else f"参赛作品 · {track.name}"
        )
        template = "yellow"
        author_line = (
            f"🎤 **创作者**：**{author_md}**　｜　**赛道**：{track.name}（{track.short_name}）"
        )

    md_parts = [
        author_line,
        f"**作品名称**：**《{title_md}》**",
    ]
    if summary:
        md_parts.append(f"**作品看点**：{escape(summary)}")
    links = [f"🔗 [查看参赛作品]({target_url})"]
    if document_url and link_url and link_url != document_url:
        links.append(f"[打开作品链接]({link_url})")
    links.append(f"📄 [大赛主文档]({CONTEST_DOC_URL})")
    md_parts.append("　｜　".join(links))

    if is_sample:
        footer = "在赛道文档投稿后，机器人会自动展播。"
    elif entry_id is None:
        footer = "打开赛道文档可查看完整作品和投票入口。"
    else:
        footer = (
            f"喜欢 {author_md} 的作品？发送「打call {entry_id}」应援加温，"
            f"或发「帮我拉票 {entry_id}」生成专属拉票文案！"
        )

    card: dict[str, Any] = {
        "schema": "2.0",
        "config": {"width_mode": "default"},
        "header": {
            "template": template,
            "title": {
                "tag": "plain_text",
                "content": header_title,
            },
            "subtitle": {
                "tag": "plain_text",
                "content": tag_text,
            },
        },
        "body": {
            "elements": [
                {"tag": "markdown", "content": "\n".join(md_parts)},
                *(
                    {
                        "tag": "img",
                        "img_key": key,
                        "alt": {"tag": "plain_text", "content": title},
                        "scale_type": "fit_horizontal",
                        "preview": True,
                    }
                    for key in image_keys
                ),
                {"tag": "markdown", "content": f"<font color='grey'>{footer}</font>"},
            ]
        },
    }

    plain = (
        f"{header_title}（{tag_text}）\n"
        f"赛道：{track.name} | 作者：{author_name}\n"
        f"作品：《{title}》\n"
        + (f"看点：{summary}\n" if summary else "")
        + f"链接：{target_url}\n{footer}"
    )
    return card, plain


def pick_inspiration(track_key: str | None = None) -> tuple[ContestTrack, str, str]:
    rng = secrets.SystemRandom()
    track = TRACK_BY_KEY.get(track_key or "") or rng.choice(CONTEST_TRACKS)
    ideas = _INSPIRATION_BANK[track.key]
    title, pitch = rng.choice(ideas)
    return track, title, pitch


def build_cheer_pitch(
    *,
    entry_id: int,
    track_key: str,
    title: str,
    author_name: str,
    summary: str,
) -> str:
    track = TRACK_BY_KEY.get(track_key, CONTEST_TRACKS[0])
    templates = (
        (
            f"🐸 奶家人紧急集合！停止内耗，来看看 {author_name} "
            f"在【{track.name}】整的狠活《{title}》！\n"
            + (f"亮点剧透：{summary}\n" if summary else "")
            + f"别划走了，你的抽象审美急需这件作品补奶！快去大赛文档给 #{entry_id} 投上一票，"
            f"或者在群里发「打call {entry_id}」精神鼓掌！"
        ),
        (
            f"📢 蛙声一片！{author_name} 带着《{title}》杀进【{track.name}】啦！\n"
            + (f"作品速览：{summary}\n" if summary else "")
            + "群主自掏腰包的大奖已经在向它招手，奶乡见奶乡，两眼笑眯眯，"
            f"顺手发个「打call {entry_id}」支持一下！"
        ),
    )
    return secrets.SystemRandom().choice(templates)
