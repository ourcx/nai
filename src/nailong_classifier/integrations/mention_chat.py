from __future__ import annotations

import logging
import os
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from ..domain.flux_roast import FLUX_CASUAL_ROAST_LINES
from ..domain.group_banter import INVITATION_LINES, ONLY_KNOW_LINES, TOPICS, InvitedPlay
from ..domain.milk_family import COLD_REPLIES, FAMILY_CHARACTERS, REPEAT_PHRASES

LOGGER = logging.getLogger(__name__)
_METADATA = re.compile(
    r"来源|出处|语录档案|梗Wiki|语料蒸馏|梗大全|[·•]|作者|摘自|出自|"
    r"https?://|www\.|——|[<>]|[\r\n]",
    re.I,
)
_COMMAND_KEYWORDS = (
    "结奶亲", "断奶亲", "看奶蛋", "孵奶蛋", "奶家族盲盒", "奶家族图鉴", "猜剪影",
    "大乱斗", "入典", "今日奶运", "奶家人配对", "取奶名", "求赐名", "找图",
    "漂流瓶", "奶龙说", "奶蛙说", "年度报告", "帮助",
)
_FAMILY_CHARACTER_COUNT = len(FAMILY_CHARACTERS)
# (触发词元组, 喂给千问的指令说明, 本地兜底的幽默建议句)
BOT_COMMAND_HINTS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("奶亲", "结亲", "恋爱", "结婚", "处对象", "cp", "CP", "和离", "分手"),
        "「结奶亲 @某人」：发起1v1自由结奶亲（确认按钮发对方私聊），"
        "满24h私聊送奶蛋；「断奶亲」解除关系",
        "想结 1v1 自由奶亲直接发「结奶亲 @某人」，满 24h 我会去私聊给你们送奶蛋哦",
    ),
    (
        ("奶蛋", "孵蛋", "生蛋", "下蛋", "孵化", "保温箱"),
        f"「看奶蛋」/「孵奶蛋」：私聊查看24h奶蛋进度或敲开奶蛋，"
        f"双亲同步解锁{_FAMILY_CHARACTER_COUNT}位奶家族新成员",
        "想孵奶蛋先发「结奶亲 @某人」锁死 1v1，满 24h 后私聊发「看奶蛋」或点按钮敲开就行",
    ),
    (
        ("盲盒", "图鉴", "108", str(_FAMILY_CHARACTER_COUNT), "奶家族", "收集", "抽卡", "送人"),
        f"「奶家族盲盒」（每日1抽）、「奶家族图鉴」（查看{_FAMILY_CHARACTER_COUNT}格收集墙）、"
        "「送盲盒 @某人 角色名」",
        f"想抽 {_FAMILY_CHARACTER_COUNT} 位奶家族成员直接发「奶家族盲盒」，"
        "发「奶家族图鉴」能看全套收集墙",
    ),
    (
        ("剪影", "猜角色", "猜猜看"),
        "「猜剪影」：开启一局奶家族剪影猜猜看，答对解锁图鉴",
        "想玩剪影猜角色直接发「猜剪影」，答对就能白嫖解锁新图鉴",
    ),
    (
        ("乱斗", "打架", "决斗", "pk", "PK", "抢鸡腿"),
        "「大乱斗 @某人」：派出奶家族角色进行3回合抢鸡腿大乱斗；「鸡腿榜」看战绩",
        "手痒想干架？直接发「大乱斗 @某人」来一局 3 回合抢鸡腿决斗",
    ),
    (
        ("入典", "黑历史", "名场面", "小本本", "典中典"),
        "回复群友消息发「入典」：生成复古红章名场面海报；「随机入典」回放名场面",
        "想把群友神发言永久挂墙？回复那条消息发「入典」，奶龙当场给你盖红章出海报",
    ),
    (
        ("奶运", "抽签", "运势", "运气", "吉凶"),
        "「今日奶运」：抽取今天的专属奶签、今日同伙与幸运色",
        "想看今天手气怎么样？直接发「今日奶运」抽一发今日专属奶签",
    ),
    (
        ("配对", "搭子", "缘分", "族谱"),
        "「奶家人配对」抽今日群友搭子、「奶CP榜」看群关系网、「我的奶族谱」查历史搭子",
        "想抽今天的群友搭子发「奶家人配对」，发「奶CP榜」还能看全群关系网",
    ),
    (
        ("奶名", "改名", "取名", "赐名", "名字"),
        "「取奶名 xxx」（每周可自选一次）或「求赐名」（不限次数随机换奶名）",
        "想换奶名直接发「取奶名 你的新名字」，或者发「求赐名」让奶龙随机赐一个",
    ),
    (
        ("找图", "表情", "搜图", "发图"),
        "「找图 一句话描述」：语义搜索群里收录的奶龙/奶蛙表情包；「随机奶图」领一张图",
        "想找表情包直接发「找图 + 一句话描述」，或者发「随机奶图」抽一张",
    ),
    (
        ("漂流瓶", "扔瓶", "捞瓶"),
        "「丢漂流瓶 内容」：丢出一只神秘漂流瓶，群友可在卡片里捞起并留言",
        "想玩漂流瓶直接发「丢漂流瓶 + 想说的话」，坐等有缘群友来捞",
    ),
    (
        ("语音", "说话", "念一下", "配音"),
        "「奶龙说 内容」/「奶蛙说 内容」：让奶龙或奶蛙用语音念出你的台词",
        "想听语音直接发「奶龙说 + 台词」或者「奶蛙说 + 台词」就行",
    ),
    (
        ("怎么玩", "有什么功能", "指令", "命令", "菜单", "攻略", "教程", "能干啥", "干嘛用"),
        "「帮助」：弹出完整功能分类导航卡片（游戏/奶名/奶签/识图/创作/语音）",
        f"想看全部玩法直接发「帮助」，里面有结奶亲孵蛋、{_FAMILY_CHARACTER_COUNT} 位奶家族图鉴、"
        "大乱斗和入典全套指令",
    ),
)


def _iter_catalog_entries(mod_catalog: Any) -> Iterable[Any]:
    if mod_catalog is None:
        return ()
    if hasattr(mod_catalog, "export_ai_catalog") and callable(mod_catalog.export_ai_catalog):
        return mod_catalog.export_ai_catalog()
    if callable(mod_catalog):
        return mod_catalog()
    return mod_catalog


def _catalog_field(entry: Any, key: str, default: Any = "") -> Any:
    if isinstance(entry, Mapping):
        return entry.get(key, default)
    return getattr(entry, key, default)


def _normalize_catalog_hints(
    mod_catalog: Any,
) -> tuple[list[tuple[tuple[str, ...], str, str]], tuple[str, ...]]:
    """将 ModRegistry.export_ai_catalog() 条目转为指令提示与动态关键词。"""
    hints: list[tuple[tuple[str, ...], str, str]] = []
    keywords: list[str] = []
    for entry in _iter_catalog_entries(mod_catalog):
        raw_cues = _catalog_field(entry, "cues", ()) or ()
        if isinstance(raw_cues, str):
            raw_cues = (raw_cues,)
        cues = tuple(str(cue).strip() for cue in raw_cues if str(cue).strip())
        name = str(_catalog_field(entry, "name", "") or "").strip()
        description = str(_catalog_field(entry, "description", "") or "").strip()
        example = str(_catalog_field(entry, "example", "") or "").strip()
        if not cues or (not description and not example):
            continue
        if example and f"「{example}」" not in description:
            cmd_desc = f"「{example}」：{description}" if description else f"「{example}」"
        else:
            cmd_desc = description or f"「{example}」"
        cmd_desc = cmd_desc[:90]
        raw_tip = str(_catalog_field(entry, "fallback_tip", "") or "").strip()
        if raw_tip:
            fallback_tip = raw_tip
        elif name and example:
            fallback_tip = f"想玩{name}直接发「{example}」就行"
        elif example:
            fallback_tip = f"可以直接发「{example}」试试"
        else:
            fallback_tip = description[:60]
        hints.append((cues, cmd_desc, fallback_tip))
        for kw in (name, example, example.split()[0] if example else ""):
            if kw and kw not in keywords:
                keywords.append(kw)
    return hints, tuple(keywords)


def _cue_matches(message: str, message_lower: str, cue: str) -> bool:
    if cue.isascii():
        return cue.lower() in message_lower
    return cue in message


def match_command_hints(
    message: str,
    *,
    limit: int = 3,
    mod_catalog: Sequence[Mapping[str, Any] | Any] | Any = None,
) -> list[tuple[str, str]]:
    """根据群友发言匹配最相关的机器人指令说明与兜底建议。

    优先匹配动态传入的 ``mod_catalog``（如 ``ModRegistry.export_ai_catalog()``），
    再补充内置 ``BOT_COMMAND_HINTS``，未传 ``mod_catalog`` 时保持原有行为。
    """
    matched: list[tuple[str, str]] = []
    seen_descs: set[str] = set()
    message_lower = message.lower()

    dynamic_hints, _ = _normalize_catalog_hints(mod_catalog)
    for cues, cmd_desc, fallback_tip in (*dynamic_hints, *BOT_COMMAND_HINTS):
        if cmd_desc in seen_descs:
            continue
        if any(_cue_matches(message, message_lower, cue) for cue in cues):
            seen_descs.add(cmd_desc)
            matched.append((cmd_desc, fallback_tip))
            if len(matched) >= limit:
                break
    return matched
_AGE = re.compile(r"[0-9零〇两一二三四五六七八九十百千万]+\s*(?:岁|周岁|个月大)")
_FROG = re.compile(r"蛙|奶娃|荷叶|池塘|呱|扣篮|🐸")
_SELF_FROG = re.compile(r"(?:我|本)(?:可是|就是|才是|是|乃)?(?:一只|一个|那只)?(?:奶[蛙娃]|蛙)")
_DRUMSTICK = re.compile(r"[鸡雞]\s*腿|🍗")
_IDENTITY = re.compile(r"你(?:到底|究竟|真的|真|该不会|难道)?(?:是(?:不是|个|只)?|是不是)"
                       r"(?:一只|一个|那只)?奶[蛙娃]|你.{0,4}奶龙还是奶[蛙娃]")
_MILK_WORDS = (
    "奶龙", "奶家", "奶蛋", "鸡腿", "小七", "天线", "含奶量", "奶味",
    "大肚肚", "肚肚", "酷酷", "干饭", "喷火", "暴暴龙", "异星", "哦齁", "捧腹",
)
_ONLY_KNOW = re.compile(
    r"你(?:不就|是不是)?(?:只会|就会|只知道)([\u4e00-\u9fffA-Za-z0-9]{1,10}?)"
    r"(?:吗|嘛|是吧|啊|吧|呀|[，。？！!?]|$)"
)
_QUESTION_CUE = re.compile(
    r"[?？]|(?:吗|呢|啥|什么|为什么|咋|怎么|是不是|能不能|行不行)(?:[啊呀呢嘛]?)$"
)
_EXCITED_CUE = re.compile(r"[!！]{1,}")
_IDENTITY_LINES = (
    "我是奶龙。群名片烫眼睛啊，你倒是看一眼",
    "我是奶龙啊，奶蛙在旁边笑得肚子都抽了",
    "我是奶龙！你这眼神，奶蛙都得斜你一眼",
    "我是奶龙，快把你手机里给我备注的那声呱删了",
    "我是奶龙。你等会儿，群名片我换成大字版",
    "我是奶龙。再认错我就管你叫隔壁群管理员",
    "我是奶龙啊，你这人脸识别是跟门禁借的？",
    "我是奶龙。你这辨认水平，奶蛙听了想申请验明正身",
    "我是奶龙，你再凑近点看，别把鼻尖算成第三个人",
    "我是奶龙！我才是奶龙！你这眼神小七看了都摇头",
    "我是奶龙，不是奶蛙！我的大肚肚 duangduang 的认不出来啊",
    "我是奶龙，我才是奶龙，旁边哦齁齁齁狂笑那个才是奶蛙",
    "我是奶龙！黄灿灿圆滚滚的正版异星幼龙，别跟绿脸的混为一谈",
    "我是奶龙啊，再把我认成青蛙，我可要原地喷火证明血统了",
    "我是奶龙，群里唯一靠大肚肚和天线就能认出来的顶流",
    "我是奶龙！你把屏幕亮度调高两格，我浑身哪块像荷叶了",
    "我是奶龙，如假包换的奶龙，下次认错要罚你发两张奶图",
    "我是奶龙！隔壁蹲池塘的才是奶蛙，咱俩连色号都不在一个频道",
    "我是奶龙啊，小七亲手认证的，不是从荷塘里蹦出来的",
    "我是奶龙，我头上长的是天线，可不是什么青蛙头套",
)
_FROG_LINES = (
    "奶蛙斜了你一眼，翻白眼的力气都省了",
    "奶蛙听完笑得肚子疼，扣个篮的工夫又想起来笑一遍",
    "这话给奶蛙听得，荷叶都往旁边挪了半米",
    "奶蛙刚跳起来扣篮，听见你这句，半空里先翻了个白眼",
    "奶蛙斜眼是出厂设置，今天专门给你调了个高清档",
    "奶蛙憋笑憋得荷叶直抖，你还搁这儿风平浪静呢",
    "奶蛙捧着肚子想站起来，想起你刚才那句话，又坐回去了",
    "奶蛙扣完篮都落地了，你那句狠话怎么还在热身",
    "奶蛙看完留了个空座，说你这出得坐下慢慢看",
    "奶蛙捧着肚子哦齁齁齁狂笑，笑声都把池塘震出波纹了",
    "哦齁齁齁哈哈哈哈哈！奶蛙已经笑倒在荷叶上抽搐了",
    "奶蛙听完直接零帧起手捧腹大笑：哦齁齁齁哈哈哈哈",
    "奶蛙张大嘴哦齁齁齁笑到模糊，荷叶都在跟着抖",
    "别说了，奶蛙已经开启两千小时捧腹大笑纯享版了：哈哈哈哈哈",
    "西格玛奶蛙刚练完核心，听见你这句连斜眼都懒得给",
    "奶蛙在荷叶上缓缓打出一个问号，然后决定继续晒太阳",
    "奶蛙呱了一声表示已阅，至于听没听进去，池塘说了算",
    "奶蛙刚把墨镜摘下来看你，三秒后又默默戴回去了",
    "奶蛙笑得差点从荷叶上滑进水里，还得靠蛙泳自救",
    "奶蛙说今天池塘信号不好，你这句它选择性没收到呱",
)
_DRAGON_FOOD_LINES = tuple(
    line for line in (*REPEAT_PHRASES, *COLD_REPLIES)
    if "鸡腿" in line and not _FROG.search(line)
) + (
    "鸡腿先递过来，奶龙嚼完再发表获奖感言",
    "奶龙饭碗都擦出反光了，你拿空气来加餐？",
    "你跟奶龙讲道理可以，边上那盘鸡腿别往回端",
    "奶龙正数鸡腿，你插一句嘴我得从头盘点",
    "鸡腿还没到，奶龙的用餐感言已经写了三版",
    "你问奶龙饿不饿，好比问饭点还准不准备上班",
    "干啥啥不行，干饭第一名！奶龙已经端好碗了",
    "我的大肚肚真的很酷酷，就是专门用来装好吃的",
    "万物皆可吃，减肥是明天的事，今天奶龙先炫为敬",
    "小七不让我多吃，可奶龙闻到香味肚子已经在叫了",
    "一提开饭，奶龙的移动速度瞬间从走路切换成闪现",
    "别跟我画大饼，画鸡腿我都嫌不能直接咬",
    "奶龙的人生信条很简单：没吃饱之前，所有道理都是背景音",
    "饭点到了还不干饭，是对奶龙圆肚肚最大的不尊重",
    "先让我垫两口，吃饱了本龙思路比小七的仪器还灵光",
    "食堂阿姨刚拿起勺子，奶龙就已经在第一排站好军姿了",
    "这香味隔着屏幕飘过来了，奶龙差点一口啃在键盘上",
    "今天胃口状态满分，再加两碗饭奶龙也能稳稳接住",
)
_DRUMSTICK_OWNER_LINES = (
    "你把奶龙的饭碗和奶蛙的篮筐认成一个了？",
    "那是奶龙的饭。奶蛙都扣完篮回来了，你还在这儿点菜",
    "奶龙守着饭碗，奶蛙守着篮筐，你端着菜单跑错场馆了",
    "找吃的问奶龙，找奶蛙得去篮板底下，你导航开反啦",
    "你往奶蛙的荷叶上点餐，奶龙在隔壁食堂拍碗呢",
    "食堂归奶龙管，池塘归奶蛙管，你这订单发错部门啦",
    "奶蛙只吃瓜不抢饭，你把餐盘端荷叶上它只能给你呱两声",
    "干饭找黄的，扣篮找绿的，下次别再把俩场馆搞混了",
    "奶龙在厨房数菜单，奶蛙在池塘晒太阳，分工明确着呢",
    "你问奶蛙要加餐，好比问奶龙怎么投三分球一样离谱",
)
_BANTER_LINES = (
    "你这脑回路，奶龙把天线掰成那样都收不到",
    "奶龙已经点头了，脑子还在赶来的路上",
    "奶龙本来听懂了，让你一解释又不会了",
    "你先别急，奶龙正给这句话测含奶量",
    "你小子挺会说，一句话把奶龙刚长出来的脑子干退化了",
    "你这句话左转了三次，我的理解还在倒车入库",
    "你继续说，我倒要看看这句最后能不能自己找着家",
    "你这逻辑进群之前是不是把连接线忘楼下了",
    "我听得特别认真，主要是怕错过你把自己绕进去的瞬间",
    "行，我先点头，等脑子追上来我再决定撤不撤回",
    "你把话搁这儿，我去给它找个能落地的地方",
    "你说完自己先别走，把刚才那个弯给我指一下",
    "懂了个大概，大概是我还得再听一遍",
    "你这话烫手啊，刚到我这儿问号就冒烟了",
    "我是奶龙，我才是奶龙！你这话听得我大肚肚一颤",
    "我的大肚肚真的很酷酷，装得下美食，装不下你这离谱逻辑",
    "干啥啥不行，干饭第一名，接你这话茬顺带算我第二名",
    "今夜星光闪闪，我爱你的心满满，但我现在只想听你说重点",
    "啊？你在说虾米，奶龙差点以为暴暴龙又来搞破坏了",
    "社会我龙哥，霸气侧漏，就凭你这句还想难倒奶龙？",
    "小七快来！这人说话比你的高科技发明还难懂",
    "再胡说八道，奶龙就要当场喷火变大给你看啦",
    "哦齁齁齁哈哈哈哈哈！你这句把旁边奶蛙都整得捧腹狂笑了",
    "哈哈哈哈哈哈！奶蛙在旁边拍着肚子笑得直抽抽，我也快绷不住了",
    "奶龙天线转了三圈，最后输出一个清澈的大问号",
    "你这发言含抽象量过高，建议立刻申报群聊非遗",
    "我刚把瓜子磕开，你就给我来这么一句重磅发言",
    "行吧，虽然没太懂，但奶龙先给你鼓个礼貌性的掌",
    "你这句听着像大招前摇，可惜奶龙已经闪现去干饭了",
    "小七说遇到听不懂的话就微笑点头，我现在笑得脸都酸了",
    "你这句话信息密度太高，奶龙得按倍速零点五重放一遍",
    "好家伙，你一开口群里温度都涨了两度，自带热场特效啊",
    "奶龙认真思考了零点三秒，决定把解释权交还给你本人",
    "听君一席话，奶龙仿佛刚听完一席话，但肚皮更饿了",
    "你是不是偷偷背着全群在练脱口秀，这包袱抖得挺响",
    "先记小本本上了，等奶龙吃饱喝足再回来给你写评语",
    "别问我怎么看，奶龙现在蹲着看，顺便仰着头鼓掌",
    "你这发言很有个人风格，建议下次附带一份中文说明书",
    "奶龙CPU烧出饭香了，你确定这句不用再翻译一下？",
    "说得好！奶龙虽然只听懂一半，但已经准备为你欢呼了",
    "今天群里这气氛，感觉随时能评出年度最佳抽象语录",
    "我原本只是路过，结果被你这句硬控在原地三秒钟",
    "行，这波算你先手开团，奶龙先去搬个小板凳围观",
    "你这话一出来，连暴暴龙都要甘拜下风直呼内行",
    "奶龙的天线刚刚收到一条奇怪波动，原来是你发消息了",
    "别紧张，奶龙只是在思考怎么用最优雅的姿势接住这句",
    "有点意思，奶龙宣布这句话成功通过了今日含奶质检",
    "你刚发完我就感觉群聊画风突变，不愧是气氛担当",
    *FLUX_CASUAL_ROAST_LINES,
)
_QUESTION_BANTER_LINES = (
    "你这一问可把奶龙问住了，我先摇晃天线搜搜信号",
    "这个问题很有深度，建议先吃饭，吃饱了答案自己浮出来",
    "问得好！但奶龙今天只负责卖萌，解答业务暂未开通",
    "你问我啊？我正想反过来问你呢，咱俩大眼瞪小眼吧",
    "好问题，奶龙已火速转发给小七，预计下顿饭前出结果",
    "按奶龙的经验来看，这题选最省力那个准没错",
    "别急着要标准答案，先听奶龙拍拍大肚肚给你占一卦",
    "你这个问题问得太精准，直接命中了本龙的知识盲区",
)
_EXCITED_BANTER_LINES = (
    "哇塞，隔着屏幕都感受到你的气势了，奶龙天线直立致敬",
    "好大的动静！奶龙刚端稳的饭碗差点跟着晃了一下",
    "收到这份热情！奶龙决定回敬你一个圆滚滚的点赞",
    "语气这么足，看来今天状态满格，奶龙给你摇旗呐喊",
    "这股冲劲太猛了，连暴暴龙看了都要往后退半步",
    "感叹号都快冲出聊天框了，奶龙先帮你接住一半能量",
)
_FAMILY_CAMEO_TEMPLATES = (
    "刚才{member}路过都停下来听你这句了",
    "我把这句话转给{member}看了，它沉默了三秒",
    "连{member}听了都觉得你今天很会整活",
    "你这话要是让{member}听见，它能当场乐半天",
    "刚刚{member}悄悄问我，群里是不是又出新梗了",
    "奶龙和{member}一致投票：你今天发言很有含奶量",
)
_SAFE_CAMEO_CHARACTERS = tuple(
    character for character in FAMILY_CHARACTERS
    if not _FROG.search(character) and not _DRUMSTICK.search(character)
)
_REACTION_LINES = (
    "你盯我半天了，咋了，我脸上有二维码？",
    "我也在想。咱俩凑一块儿，正好一个字没说",
    "你发个表情就等我交作业啊？笔给你",
    "你再盯一会儿，奶龙都要被你识图了",
    "脸到了，字呢，分两趟快递啊？",
    "你先眨一下眼，我分不清这是在沉思还是信号断了",
    "一个字都没花，就想白嫖我一段内心戏？",
    "挺好，今天的发言经费全用在脸上了",
    "光递眼色啊？我这天线只收明文",
    "你就搁那儿看吧，奶龙都快学会对焦了",
    "收到一张脸，配套的使用说明你忘发了",
    "表情包开完会了没，派个字出来当发言人",
    "啥也没说就艾特我，怎么，想听奶龙表演原地卖萌？",
    "空手艾特奶龙，你是把想说的话存在草稿箱忘发了？",
    "只敲了个寂寞就跑？奶龙天线都白竖起来了",
    "行，静音模式聊天是吧，那奶龙也回你一个深沉凝视",
    "呼叫奶龙却不发暗号，这是在测试我有没有在线摸鱼？",
    "检测到一条含字量为零的召唤，奶龙先探出半个脑袋看看",
)


def plain_line(text: str, *, max_len: int = 64) -> str:
    text = text.strip().strip("“”\"")
    text = re.sub(r"^(?:奶龙|奶蛙)[：:]\s*", "", text)
    text = re.sub(r"[。．.]+([’”」』）)]*)$", r"\1", text).rstrip()
    return text if 0 < len(text) <= max_len and not _METADATA.search(text) else ""


def choose_chat_reply(
    message: str | None = None,
    *,
    mod_catalog: Sequence[Mapping[str, Any] | Any] | Any = None,
) -> bool:
    # 命中明确玩法/模组线索时优先进入千问对话与指令建议；普通群聊 @ 只有一成机会发指南。
    if message and match_command_hints(message, limit=1, mod_catalog=mod_catalog):
        return True
    return secrets.randbelow(10) != 0


def _fresh_lines(pool: list[str], recent: tuple[str, ...]) -> list[str]:
    lines = list(dict.fromkeys(filter(None, (plain_line(line) for line in pool))))
    if not lines:
        lines = [plain_line(line) for line in _BANTER_LINES]
    fresh = [line for line in lines if line not in recent]
    if not fresh:
        # 小场景的台词用完才轮回，从本群最久没说的那句开始。
        return [max(lines, key=lambda line: recent[::-1].index(line))]
    return secrets.SystemRandom().sample(fresh, min(4, len(fresh)))


@dataclass(frozen=True)
class MentionReply:
    text: str
    play: InvitedPlay | None = None


_NAIWA_IDENTITY_LINES = (
    "我是奶蛙！荷叶上最靓的仔，旁边偷吃鸡腿那个才是奶龙",
    "我是奶蛙啊！哦齁齁齁，群名片写着「我是奶蛙」你都没瞅见？",
    "我是奶蛙，别把我跟隔壁干饭大肚肚的奶龙认混了",
    "我是奶蛙！刚扣完篮回来，你这眼神荷叶都替你捏把汗",
    "我是奶蛙，正经绿皮肤荷塘顶流，要鸡腿找飞书那边奶龙去",
    "我是奶蛙呱！正宗荷塘常驻选手，笑声十里外就能认出来",
    "我是奶蛙啊，绿油油的颜值这么显眼，怎么还能认错呢",
    "我是奶蛙！斜眼和扣篮是我的招牌，大肚肚才是隔壁那位",
    "我是奶蛙，荷叶房本上写着我名字呢，下次别叫串门了",
    "我是奶蛙！再叫错我就开启两千小时捧腹大笑提醒你",
)
_NAIWA_BANTER_LINES = (
    "奶蛙斜了你一眼，荷叶都往旁边挪了半米",
    "哦齁齁齁哈哈哈哈！奶蛙听完直接零帧起手捧腹大笑",
    "奶蛙刚跳起来扣篮，听见你这句差点半空笑场",
    "你这脑回路，奶蛙在荷叶上晒太阳都听愣了",
    "奶蛙已经点头了，荷塘信号还在加载中",
    "你先别急，奶蛙正给你这句话测荷塘含奶量",
    "奶蛙憋笑憋得荷叶直抖，你还搁这儿一本正经呢",
    "行，奶蛙先记在小荷叶上，等会儿再决定笑不笑",
    "奶蛙缓缓吐出一个泡泡，代表对这句话的高度迷惑",
    "西格玛奶蛙看完沉默两秒，决定继续专注健身",
    "你这话刚落进池塘，整片荷叶都在替你鼓掌呱",
    "奶蛙把墨镜往上推了推，觉得你小子今天很有想法",
    "行吧行吧，奶蛙允许你今天坐我旁边那片荷叶",
    "奶蛙听完蛙跳都停在半空了，你再讲两句我听听",
    "这句够抽象，奶蛙直接给你颁个荷塘荣誉证书呱",
    "奶蛙一边蹲坑发呆一边点赞，主打一个松弛捧场",
)
_NAIWA_QUESTION_BANTER_LINES = (
    "你问奶蛙啊？荷叶摇了三下，意思是先躺一会儿再想",
    "好问题呱，奶蛙刚想回答就被一阵蛙鸣打断了",
    "这题奶蛙也不确定，建议抛片荷叶正面朝上就干",
    "别问了，问就是奶蛙斜眼看破不说破呱",
)
_NAIWA_REACTION_LINES = (
    "你盯奶蛙半天了，荷叶上有二维码啊？",
    "奶蛙也回盯你一眼，咱俩凑一块儿正好一个字没说",
    "一个字都没发就艾特奶蛙，想白嫖我一段呱呱独白？",
    "收到一张脸，配套台词忘发啦？发「/随机梗图」我替你说",
    "光冒泡不说话？池塘里比你话少的只有那块石头呱",
    "空手召唤奶蛙，至少也得带个笑话当入场券吧",
    "奶蛙探出半个绿脑袋看了一圈，原来你在练习眼神交流",
    "啥字没打就喊我，荷叶都替我尴尬得卷边了呱",
)


def _dynamic_family_cameos(count: int = 3) -> list[str]:
    if not _SAFE_CAMEO_CHARACTERS:
        return []
    rng = secrets.SystemRandom()
    members = rng.sample(_SAFE_CAMEO_CHARACTERS, min(count, len(_SAFE_CAMEO_CHARACTERS)))
    templates = rng.sample(_FAMILY_CAMEO_TEMPLATES, min(len(members), len(_FAMILY_CAMEO_TEMPLATES)))
    return [
        template.format(member=member)
        for template, member in zip(templates, members, strict=True)
    ]


async def select_mention_reply(
    message: str,
    quote: str,
    recent: tuple[str, ...] = (),
    *,
    group_pairing: bool = True,
    allow_guess: bool = True,
    persona: str = "nailong",
    mod_catalog: Sequence[Mapping[str, Any] | Any] | Any = None,
) -> MentionReply:
    invited = {}
    is_naiwa = persona == "naiwa"
    frog = bool(_FROG.search(message))
    food = not frog and bool(_DRUMSTICK.search(message) or re.search(r"饿|开饭|干饭", message))
    clean_quote = plain_line(quote)
    verbatim = True
    matching_topics = [t for t in TOPICS if any(cue in message for cue in t.cues)]
    topic = secrets.choice(matching_topics) if matching_topics else None
    word = _ONLY_KNOW.search(message)
    _, dynamic_keywords = _normalize_catalog_hints(mod_catalog)
    cmd_matches = match_command_hints(message, mod_catalog=mod_catalog)
    cmd_descriptions = [desc for desc, _ in cmd_matches]
    cmd_fallbacks = [tip for _, tip in cmd_matches]
    if cmd_matches and not _IDENTITY.search(message) and not food:
        # 命中明确玩法/求助线索时，优先把准确指令喂给千问自由组织幽默建议，本地兜底也带指令提示。
        verbatim = False
        pool = list(cmd_fallbacks) + list(_BANTER_LINES[:6])
    elif _IDENTITY.search(message):
        pool = list(_NAIWA_IDENTITY_LINES if is_naiwa else _IDENTITY_LINES)
    elif frog and (_DRUMSTICK.search(message) or not topic):
        pool = list(_FROG_LINES)
        if _DRUMSTICK.search(message):
            pool = list(_DRUMSTICK_OWNER_LINES)
        elif clean_quote.startswith("奶蛙") and not _DRUMSTICK.search(clean_quote):
            pool.append(clean_quote)
    elif food:
        pool = list(_DRAGON_FOOD_LINES)
    elif not re.search(r"\w", message):
        pool = list(_NAIWA_REACTION_LINES if is_naiwa else _REACTION_LINES)
    elif topic:
        pool = list(topic.replies)
        # 只有相关场景才邀请。中间至少隔三次闲聊；说过的邀请也参与轮换。
        if (
            topic.invites and not INVITATION_LINES.intersection(recent[-3:])
            and (any(cue in message for cue in ("玩什么", "玩啥")) or secrets.randbelow(3) == 0)
        ):
            invited = {
                invite.text: invite.play for invite in topic.invites
                if invite.text not in recent
                and (group_pairing or invite.play is not InvitedPlay.PAIR)
                and (allow_guess or invite.play is not InvitedPlay.GUESS)
            }
            if invited:
                pool = list(invited)
    elif word:
        pool = [template.format(word=word[1]) for template in ONLY_KNOW_LINES]
    else:
        verbatim = False
        is_question = bool(_QUESTION_CUE.search(message.strip()))
        is_excited = bool(_EXCITED_CUE.search(message))
        if is_naiwa:
            pool = list(_NAIWA_BANTER_LINES) + list(_FROG_LINES)
            if is_question:
                pool.extend(_NAIWA_QUESTION_BANTER_LINES)
        else:
            banter_pool = [
                line for line in _BANTER_LINES
                if not _DRUMSTICK.search(line)
                and "flux" not in line.lower()
                and "meego" not in line.lower()
            ]
            if is_question:
                pool = list(_QUESTION_BANTER_LINES) + banter_pool + _dynamic_family_cameos(3)
            else:
                pool = banter_pool + [
                    line for line in COLD_REPLIES
                    if not _FROG.search(line)
                    and not _DRUMSTICK.search(line)
                    and "flux" not in line.lower()
                    and "meego" not in line.lower()
                ]
                if is_excited:
                    pool.extend(_EXCITED_BANTER_LINES)
                pool.extend(_dynamic_family_cameos(3))
        if clean_quote and not _FROG.search(clean_quote) and not _DRUMSTICK.search(clean_quote):
            pool.append(clean_quote)
    lines = _fresh_lines(pool, recent)
    # 只有本次真的抽到了邀约，才携带预设动作；群友、语录或模型生成的文字都不能触发指令。
    line = await _choose_line(
        message, lines, verbatim, recent,
        commands=cmd_descriptions or None,
        prefer_fallback=cmd_fallbacks[0] if cmd_fallbacks else None,
        extra_keywords=dynamic_keywords,
    )
    return MentionReply(line, invited.get(line))


async def mention_chat_reply(
    message: str,
    quote: str,
    recent: tuple[str, ...] = (),
    *,
    mod_catalog: Sequence[Mapping[str, Any] | Any] | Any = None,
) -> str:
    return (await select_mention_reply(message, quote, recent, mod_catalog=mod_catalog)).text


async def _choose_line(
    message: str,
    lines: list[str],
    verbatim: bool,
    recent: tuple[str, ...],
    *,
    commands: list[str] | None = None,
    prefer_fallback: str | None = None,
    extra_keywords: tuple[str, ...] = (),
) -> str:
    fallback = (
        prefer_fallback
        if (prefer_fallback and prefer_fallback not in recent)
        else secrets.choice(lines)
    )
    url, token = os.getenv("NAILONG_QWEN_URL"), os.getenv("NAILONG_QWEN_TOKEN")
    if not url or not token:
        return fallback
    try:
        payload: dict[str, object] = {
            "message": message[:160],
            "lines": lines,
            "verbatim": verbatim,
        }
        if commands:
            payload["commands"] = commands[:4]
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
            response.raise_for_status()
            text = response.json()["text"]
            answer = plain_line(text, max_len=96) if isinstance(text, str) else ""
            if answer in lines:
                return answer
            if (
                verbatim or answer in recent
                or _SELF_FROG.search(answer) or _DRUMSTICK.search(answer)
            ):
                return fallback
            # 小模型容易给角色编年龄；数字年龄只有在本次语料里出现过才采用。
            ages = _AGE.findall(answer)
            all_cmd_keywords = (*_COMMAND_KEYWORDS, *extra_keywords)
            has_cmd_keyword = any(kw in answer for kw in all_cmd_keywords)
            if (
                answer and all(any(age in line for line in lines) for age in ages)
                and (
                    has_cmd_keyword
                    or any(word in answer for word in _MILK_WORDS)
                    or any(pair in answer for pair in re.findall(r"(?=([\w]{2}))", message[:160]))
                )
            ):
                return answer
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        LOGGER.info("Mention chat used local phrase (%s)", type(error).__name__)
    return fallback
