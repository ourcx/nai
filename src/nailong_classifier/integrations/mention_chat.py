from __future__ import annotations

import logging
import os
import re
import secrets
from dataclasses import dataclass

import httpx

from ..domain.flux_roast import FLUX_CASUAL_ROAST_LINES
from ..domain.group_banter import INVITATION_LINES, ONLY_KNOW_LINES, TOPICS, InvitedPlay
from ..domain.milk_family import COLD_REPLIES, REPEAT_PHRASES

LOGGER = logging.getLogger(__name__)
_METADATA = re.compile(
    r"来源|出处|语录档案|梗Wiki|语料蒸馏|梗大全|[·•]|作者|摘自|出自|"
    r"https?://|www\.|——|[@＠<>]|[\r\n]",
    re.I,
)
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
_IDENTITY_LINES = (
    "我是奶龙。群名片烫眼睛啊，你倒是看一眼。",
    "我是奶龙啊，奶蛙在旁边笑得肚子都抽了。",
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

)
_FROG_LINES = (
    "奶蛙斜了你一眼，翻白眼的力气都省了。",
    "奶蛙听完笑得肚子疼，扣个篮的工夫又想起来笑一遍。",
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

)
_DRAGON_FOOD_LINES = tuple(line for line in (*REPEAT_PHRASES, *COLD_REPLIES) if "鸡腿" in line) + (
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

)
_DRUMSTICK_OWNER_LINES = (
    "你把奶龙的饭碗和奶蛙的篮筐认成一个了？",
    "那是奶龙的饭。奶蛙都扣完篮回来了，你还在这儿点菜",
    "奶龙守着饭碗，奶蛙守着篮筐，你端着菜单跑错场馆了",
    "找吃的问奶龙，找奶蛙得去篮板底下，你导航开反啦",
    "你往奶蛙的荷叶上点餐，奶龙在隔壁食堂拍碗呢",

)
_BANTER_LINES = (
    "你这脑回路，奶龙把天线掰成那样都收不到。",
    "奶龙已经点头了，脑子还在赶来的路上。",
    "奶龙本来听懂了，让你一解释又不会了。",
    "你先别急，奶龙正给这句话测含奶量。",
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
    *FLUX_CASUAL_ROAST_LINES,
)
_REACTION_LINES = (
    "你盯我半天了，咋了，我脸上有二维码？",
    "我也在想。咱俩凑一块儿，正好一个字没说。",
    "你发个表情就等我交作业啊？笔给你。",
    "你再盯一会儿，奶龙都要被你识图了",
    "脸到了，字呢，分两趟快递啊？",
    "你先眨一下眼，我分不清这是在沉思还是信号断了",
    "一个字都没花，就想白嫖我一段内心戏？",
    "挺好，今天的发言经费全用在脸上了",
    "光递眼色啊？我这天线只收明文",
    "你就搁那儿看吧，奶龙都快学会对焦了",
    "收到一张脸，配套的使用说明你忘发了",
    "表情包开完会了没，派个字出来当发言人",

)


def plain_line(text: str) -> str:
    text = text.strip().strip("“”\"")
    text = re.sub(r"^(?:奶龙|奶蛙)[：:]\s*", "", text)
    text = re.sub(r"[。．.]+([’”」』）)]*)$", r"\1", text).rstrip()
    return text if 0 < len(text) <= 64 and not _METADATA.search(text) else ""


def choose_chat_reply() -> bool:
    # 普通群聊 @ 只有一成机会发指南。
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
    "我是奶蛙！荷叶上最靓的仔，旁边偷吃鸡腿那个才是奶龙。",
    "我是奶蛙啊！哦齁齁齁，群名片写着「我是奶蛙」你都没瞅见？",
    "我是奶蛙，别把我跟隔壁干饭大肚肚的奶龙认混了。",
    "我是奶蛙！刚扣完篮回来，你这眼神荷叶都替你捏把汗。",
    "我是奶蛙，正经绿皮肤荷塘顶流，要鸡腿找飞书那边奶龙去。",
)
_NAIWA_BANTER_LINES = (
    "奶蛙斜了你一眼，荷叶都往旁边挪了半米。",
    "哦齁齁齁哈哈哈哈！奶蛙听完直接零帧起手捧腹大笑。",
    "奶蛙刚跳起来扣篮，听见你这句差点半空笑场。",
    "你这脑回路，奶蛙在荷叶上晒太阳都听愣了。",
    "奶蛙已经点头了，荷塘信号还在加载中。",
    "你先别急，奶蛙正给你这句话测荷塘含奶量。",
    "奶蛙憋笑憋得荷叶直抖，你还搁这儿一本正经呢。",
    "行，奶蛙先记在小荷叶上，等会儿再决定笑不笑。",
)
_NAIWA_REACTION_LINES = (
    "你盯奶蛙半天了，荷叶上有二维码啊？",
    "奶蛙也回盯你一眼，咱俩凑一块儿正好一个字没说。",
    "一个字都没发就 @奶蛙，想白嫖我一段呱呱独白？",
    "收到一张脸，配套台词忘发啦？发「/随机梗图」我替你说。",
)


async def select_mention_reply(
    message: str,
    quote: str,
    recent: tuple[str, ...] = (),
    *,
    group_pairing: bool = True,
    allow_guess: bool = True,
    persona: str = "nailong",
) -> MentionReply:
    invited = {}
    is_naiwa = persona == "naiwa"
    frog = bool(_FROG.search(message))
    food = not frog and bool(_DRUMSTICK.search(message) or re.search(r"饿|开饭|干饭", message))
    clean_quote = plain_line(quote)
    verbatim = True
    topic = next((t for t in TOPICS if any(cue in message for cue in t.cues)), None)
    word = _ONLY_KNOW.search(message)
    if _IDENTITY.search(message):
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
        if is_naiwa:
            pool = list(_NAIWA_BANTER_LINES) + list(_FROG_LINES)
        else:
            pool = [
                line for line in (*COLD_REPLIES, *REPEAT_PHRASES)
                if not _FROG.search(line) and not _DRUMSTICK.search(line)
            ] + [
                line for line in _BANTER_LINES
                if not _DRUMSTICK.search(line)
            ]
        if clean_quote and not _FROG.search(clean_quote) and not _DRUMSTICK.search(clean_quote):
            pool.append(clean_quote)
    lines = _fresh_lines(pool, recent)
    # 只有本次真的抽到了邀约，才携带预设动作；群友、语录或模型生成的文字都不能触发指令。
    line = await _choose_line(message, lines, verbatim, recent)
    return MentionReply(line, invited.get(line))


async def mention_chat_reply(message: str, quote: str, recent: tuple[str, ...] = ()) -> str:
    return (await select_mention_reply(message, quote, recent)).text


async def _choose_line(
    message: str, lines: list[str], verbatim: bool, recent: tuple[str, ...],
) -> str:
    fallback = secrets.choice(lines)
    url, token = os.getenv("NAILONG_QWEN_URL"), os.getenv("NAILONG_QWEN_TOKEN")
    if not url or not token:
        return fallback
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json={"message": message[:160], "lines": lines, "verbatim": verbatim},
            )
            response.raise_for_status()
            text = response.json()["text"]
            answer = plain_line(text) if isinstance(text, str) else ""
            if answer in lines:
                return answer
            if (
                verbatim or answer in recent
                or _SELF_FROG.search(answer) or _DRUMSTICK.search(answer)
            ):
                return fallback
            # 小模型容易给角色编年龄；数字年龄只有在本次语料里出现过才采用。
            ages = _AGE.findall(answer)
            if (
                answer and all(any(age in line for line in lines) for age in ages)
                and "「" not in answer
                and (
                    any(word in answer for word in _MILK_WORDS)
                    or any(pair in answer for pair in re.findall(r"(?=([\w]{2}))", message[:160]))
                )
            ):
                return answer
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        LOGGER.info("Mention chat used local phrase (%s)", type(error).__name__)
    return fallback
