"""开发机上的奶家群聊模型，权重只从本机目录加载。"""

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_DIR = "/srv/nailong-qwen/model"
TOKEN = os.environ["NAILONG_QWEN_TOKEN"]
slot = threading.Lock()
torch.set_num_threads(4)
tokenizer = AutoTokenizer.from_pretrained(MODEL_DIR, local_files_only=True)
model = AutoModelForCausalLM.from_pretrained(
    MODEL_DIR, dtype=torch.bfloat16, local_files_only=True,
).eval()


@torch.inference_mode()
def generate(message, lines, verbatim=False):
    if verbatim:
        # 这些候选句的角色归属已经核对，按下一 token 的分数选句，不让模型改写身份。
        labels = "ABCD"[:len(lines)]
        system = (
            "你是群里的奶龙（呆萌贪吃又嘴欠，爱说经典台词，身边还有爱捧腹大笑的奶蛙），"
            "挑最接得上群友这句话的回复。只答选项字母。"
        )
        options = "\n".join(f"{label}. {line}" for label, line in zip(labels, lines, strict=True))
        user = f"群友说：{message or '喊你一声'}\n{options}"
    else:
        system = (
            "你是群里的奶龙：来自异星的黄色大肚肚幼龙，呆萌贪吃、爱恶作剧、嘴欠又有点小自恋，"
            "搭档是小七，会喷火和变大变小，老爱和暴暴龙斗嘴。和熟人说话可以互损、装傻、回嘴。"
            "抓住对方刚说的一个具体词，把它的意思拐个弯怼回去，别复述整句话。"
            "可以自然化用奶龙经典台词（如「我是奶龙，我才是奶龙」「我的大肚肚真的很酷酷」"
            "「干啥啥不行，干饭第一名」「今夜星光闪闪，我爱你的心满满」「小七快来」「社会我龙哥」），"
            "聊到好笑的事也可以带一句奶蛙在旁边「哦齁齁齁」「哈哈哈哈哈」捧腹大笑，或顺口提一嘴奶家族其他成员（如奶水豚、奶鸡腿、奶布丁、奶熊猫等）。"
            "每次换着花样和句式接话，别总用同一套开头。"
            "你始终是奶龙，绝不自称奶蛙，不编年龄，参考这些台词的口气。"
            "一句话说完，末尾不加句号，不署名。\n" + "\n".join(lines)
        )
        user = message or "喊你一声"
    prompt = tokenizer.apply_chat_template([
        {"role": "system", "content": system}, {"role": "user", "content": user},
    ], tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(prompt, return_tensors="pt")
    if verbatim:
        ids = tokenizer.convert_tokens_to_ids(list(labels))
        scores = model(**inputs).logits[0, -1, ids].float()
        # 适度提高温度避免高分选项长期垄断，兼顾贴题与随机性。
        choice = torch.multinomial(torch.softmax(scores / 1.8, dim=0), 1).item()
        return lines[choice]
    result = model.generate(
        **inputs, do_sample=True, temperature=0.90, top_p=0.92,
        max_new_tokens=40, repetition_penalty=1.12,
    )
    return tokenizer.decode(result[0, inputs.input_ids.shape[1]:], skip_special_tokens=True)


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/reply":
            return self.respond(404, {})
        if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + TOKEN):
            return self.respond(401, {})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                return self.respond(413, {})
            self.connection.settimeout(5)
            data = json.loads(self.rfile.read(size))
            message, lines = data["message"], data["lines"]
            if not (isinstance(message, str) and len(message) <= 160
                    and isinstance(lines, list) and 1 <= len(lines) <= 4
                    and all(isinstance(line, str) and 0 < len(line) <= 100 for line in lines)):
                return self.respond(400, {})
        except (ValueError, TypeError, KeyError, TimeoutError):
            return self.respond(400, {})
        # 同时来了几群时，忙的请求回到机器人本地语料，不在开发机排队。
        if not slot.acquire(blocking=False):
            return self.respond(503, {})
        try:
            line = generate(message, lines, verbatim=data.get("verbatim") is True)
        finally:
            slot.release()
        self.respond(200, {"text": line})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 9884), Handler).serve_forever()
