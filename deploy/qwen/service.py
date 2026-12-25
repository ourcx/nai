"""开发机上的奶家群聊与指令路由模型，权重只从本机目录加载。"""

from __future__ import annotations

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_DIR = "/srv/nailong-qwen/model"
TOKEN = os.environ.get("NAILONG_QWEN_TOKEN", "")
DISPATCH_CONFIDENCE_THRESHOLD = float(os.environ.get("NAILONG_QWEN_DISPATCH_MIN_PROB", "0.45"))
slot = threading.Lock()
_model_lock = threading.Lock()
tokenizer = None
model = None

_CORE_COMMANDS_GUIDE = (
    "你会这些群聊指令（仅当群友想玩、求助或提到相关玩法时自然推荐，用「」括起指令；"
    "纯闲聊就正常接梗不硬塞）："
    "「结奶亲 @某人」（1v1结亲，满24h私聊送奶蛋孵化奶家族新成员）、"
    "「断奶亲」、「看奶蛋」/「孵奶蛋」、"
    "「奶家族盲盒」（每日1抽）、「奶家族图鉴」（全套收集墙）、「猜剪影」、「大乱斗 @某人」、"
    "「入典」（回复群友神发言做海报）、「今日奶运」、「奶家人配对」、「取奶名 xxx」/「求赐名」、"
    "「找图 描述」、「丢漂流瓶 内容」、「奶龙说 xxx」、「帮助」。"
)


def _ensure_model():
    global tokenizer, model
    if tokenizer is not None and model is not None:
        return tokenizer, model
    with _model_lock:
        if tokenizer is not None and model is not None:
            return tokenizer, model
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        torch.set_num_threads(4)
        tokenizer = AutoTokenizer.from_pretrained(MODEL_DIR, local_files_only=True)
        model = AutoModelForCausalLM.from_pretrained(
            MODEL_DIR, dtype=torch.bfloat16, local_files_only=True,
        ).eval()
        return tokenizer, model


def validate_reply_payload(data: object) -> tuple[str, list[str], bool, list[str] | None] | None:
    if not isinstance(data, dict):
        return None
    message = data.get("message")
    lines = data.get("lines")
    raw_commands = data.get("commands")
    commands = None
    if raw_commands is not None:
        if not (
            isinstance(raw_commands, list)
            and len(raw_commands) <= 4
            and all(isinstance(c, str) and 0 < len(c) <= 90 for c in raw_commands)
        ):
            return None
        commands = raw_commands or None
    if not (
        isinstance(message, str)
        and len(message) <= 160
        and isinstance(lines, list)
        and 1 <= len(lines) <= 4
        and all(isinstance(line, str) and 0 < len(line) <= 100 for line in lines)
    ):
        return None
    return message, lines, data.get("verbatim") is True, commands


def validate_dispatch_payload(data: object) -> tuple[str, list[dict[str, str]]] | None:
    if not isinstance(data, dict):
        return None
    message = data.get("message")
    raw_tools = data.get("tools")
    if not (isinstance(message, str) and 0 < len(message.strip()) <= 160):
        return None
    if not isinstance(raw_tools, list) or len(raw_tools) > 9:
        return None
    tools: list[dict[str, str]] = []
    for item in raw_tools:
        if not isinstance(item, dict):
            return None
        mod_id = item.get("mod_id")
        description = item.get("description")
        example = item.get("example")
        if not (
            isinstance(mod_id, str)
            and 0 < len(mod_id.strip()) <= 64
            and isinstance(description, str)
            and len(description) <= 120
            and isinstance(example, str)
            and 0 < len(example.strip()) <= 64
        ):
            return None
        tools.append(
            {
                "mod_id": mod_id.strip(),
                "description": description.strip(),
                "example": example.strip(),
            }
        )
    return message.strip(), tools


def build_dispatch_messages(message: str, tools: list[dict[str, str]]) -> list[dict[str, str]]:
    """构造面向 Qwen2.5-0.5B-Instruct 的超紧凑单 token 路由提示词。"""
    option_lines = ["0. 仅闲聊，不调用任何功能"]
    for idx, tool in enumerate(tools, start=1):
        desc = tool["description"] or tool["mod_id"]
        option_lines.append(f"{idx}. {desc}（指令：{tool['example']}）")
    system = (
        "你是奶龙机器人的指令路由器。判断群友这句话是否明确想触发下面某个功能。"
        "如果只是闲聊、吐槽、打招呼或不确定，必须选0。只输出一个数字编号。"
    )
    user = f"群友说：{message}\n" + "\n".join(option_lines)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def select_dispatch_result(
    tools: list[dict[str, str]],
    probs: list[float],
    *,
    min_prob: float = DISPATCH_CONFIDENCE_THRESHOLD,
) -> dict[str, str]:
    """根据选项概率分布（0=chat, 1..N=tools）确定性产出路由结果。"""
    if not tools or len(probs) != len(tools) + 1:
        return {"action": "chat"}
    best_idx = max(range(len(probs)), key=lambda idx: probs[idx])
    if best_idx == 0 or probs[best_idx] < min_prob:
        return {"action": "chat"}
    chosen = tools[best_idx - 1]
    return {
        "action": "invoke",
        "mod_id": chosen["mod_id"],
        "command": chosen["example"],
    }


def generate(message, lines, verbatim=False, commands=None):
    import torch

    tok, mdl = _ensure_model()
    with torch.inference_mode():
        if verbatim:
            # 这些候选句的角色归属已经核对，按下一 token 的分数选句，不让模型改写身份。
            labels = "ABCD"[: len(lines)]
            system = (
                "你是群里的奶龙（呆萌贪吃又嘴欠，爱说经典台词，身边还有爱捧腹大笑的奶蛙），"
                "挑最接得上群友这句话的回复。只答选项字母。"
            )
            options = "\n".join(
                f"{label}. {line}" for label, line in zip(labels, lines, strict=True)
            )
            user = f"群友说：{message or '喊你一声'}\n{options}"
        else:
            cmd_block = (
                "群友可能想用以下指令，请在幽默接话的同时自然给出其中最合适的一条指令建议（指令用「」括起）：\n"
                + "\n".join(f"- {item}" for item in commands)
                + "\n"
                if commands
                else _CORE_COMMANDS_GUIDE + "\n"
            )
            system = (
                "你是群里的奶龙：来自异星的黄色大肚肚幼龙，呆萌贪吃、爱恶作剧、嘴欠又有点小自恋，"
                "搭档是小七，会喷火和变大变小，老爱和暴暴龙斗嘴。和熟人说话可以互损、装傻、回嘴。"
                "抓住对方刚说的一个具体词，把它的意思拐个弯怼回去，别复述整句话。"
                "可以自然化用奶龙经典台词（如「我是奶龙，我才是奶龙」「我的大肚肚真的很酷酷」"
                "「干啥啥不行，干饭第一名」「今夜星光闪闪，我爱你的心满满」「小七快来」「社会我龙哥」），"
                "聊到好笑的事也可以带一句奶蛙在旁边「哦齁齁齁」「哈哈哈哈哈」捧腹大笑，或顺口提一嘴奶家族其他成员（如奶水豚、奶鸡腿、奶布丁、奶熊猫等）。"
                "每次换着花样和句式接话，别总用同一套开头。"
                "你始终是奶龙，绝不自称奶蛙，不编年龄，参考这些台词的口气。\n"
                + cmd_block
                + "一句话说完，末尾不加句号，不署名。\n"
                + "\n".join(lines)
            )
            user = message or "喊你一声"
        prompt = tok.apply_chat_template(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            tokenize=False,
            add_generation_prompt=True,
        )
        inputs = tok(prompt, return_tensors="pt")
        if verbatim:
            ids = tok.convert_tokens_to_ids(list(labels))
            scores = mdl(**inputs).logits[0, -1, ids].float()
            # 适度提高温度避免高分选项长期垄断，兼顾贴题与随机性。
            choice = torch.multinomial(torch.softmax(scores / 1.8, dim=0), 1).item()
            return lines[choice]
        result = mdl.generate(
            **inputs,
            do_sample=True,
            temperature=0.88,
            top_p=0.92,
            max_new_tokens=64,
            repetition_penalty=1.12,
        )
        return tok.decode(result[0, inputs.input_ids.shape[1] :], skip_special_tokens=True)


def dispatch(message: str, tools: list[dict[str, str]]) -> dict[str, str]:
    """用单次前向 pass 的数字选项概率完成确定性指令路由（0=chat, 1..N=invoke）。"""
    if not tools:
        return {"action": "chat"}
    import torch

    tok, mdl = _ensure_model()
    with torch.inference_mode():
        messages = build_dispatch_messages(message, tools)
        prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tok(prompt, return_tensors="pt")
        labels = [str(idx) for idx in range(len(tools) + 1)]
        ids = tok.convert_tokens_to_ids(labels)
        scores = mdl(**inputs).logits[0, -1, ids].float()
        probs = torch.softmax(scores, dim=0).tolist()
        return select_dispatch_result(tools, probs)


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, *, max_bytes: int):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= max_bytes:
            self.respond(413, {})
            return None
        self.connection.settimeout(5)
        return json.loads(self.rfile.read(size))

    def do_POST(self):
        if self.path not in {"/reply", "/dispatch"}:
            return self.respond(404, {})
        if not TOKEN or not hmac.compare_digest(
            self.headers.get("Authorization", ""), "Bearer " + TOKEN
        ):
            return self.respond(401, {})

        if self.path == "/reply":
            try:
                data = self._read_json(max_bytes=4096)
                if data is None:
                    return
                parsed = validate_reply_payload(data)
                if parsed is None:
                    return self.respond(400, {})
            except (ValueError, TypeError, KeyError, TimeoutError):
                return self.respond(400, {})
            message, lines, verbatim, commands = parsed
            # 同时来了几群时，忙的请求回到机器人本地语料，不在开发机排队。
            if not slot.acquire(blocking=False):
                return self.respond(503, {})
            try:
                line = generate(message, lines, verbatim=verbatim, commands=commands)
            finally:
                slot.release()
            return self.respond(200, {"text": line})

        # POST /dispatch
        try:
            data = self._read_json(max_bytes=8192)
            if data is None:
                return
            parsed_dispatch = validate_dispatch_payload(data)
            if parsed_dispatch is None:
                return self.respond(400, {})
        except (ValueError, TypeError, KeyError, TimeoutError):
            return self.respond(400, {})
        message, tools = parsed_dispatch
        if not tools:
            return self.respond(200, {"action": "chat"})
        if not slot.acquire(blocking=False):
            return self.respond(503, {})
        try:
            result = dispatch(message, tools)
        finally:
            slot.release()
        return self.respond(200, result)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("NAILONG_QWEN_TOKEN is required")
    _ensure_model()
    ThreadingHTTPServer(("127.0.0.1", 9884), Handler).serve_forever()
