"""OpenAI chat turns over a text-only model. Only OpenCode runs the tools."""
import json
import re
import secrets
from uuid import uuid4

from jsonschema import Draft202012Validator, ValidationError
from jsonschema.exceptions import SchemaError, UnknownType
from referencing.exceptions import Unresolvable


class ProtocolError(ValueError):
    pass


def pack(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ProtocolError("Duplicate key")
    return result


def check_refs(node):
    if isinstance(node, list):
        for item in node:
            check_refs(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key in ("$ref", "$dynamicRef") and not str(value).startswith("#"):
                raise ProtocolError("Remote schema references are disabled")
            check_refs(value)


# The credit footer bridge.footer_text() appends to a final answer, and the /aipass-usage reply: recognised here
# only so a balance never travels upstream inside the conversation history.
_NUM = r"\d[\d,]*(?:\.\d+)?"
FOOTER = re.compile(r"\n\nAiPASS · (?:เครดิตคงเหลือ " + _NUM + " / " + _NUM + r" \(" + _NUM + r"%\)"
                    r"|อ่านเครดิตไม่ทัน · /aipass-usage)\s*\Z")
USAGE_PREFIX = "AiPASS เครดิตคงเหลือ "
USAGE_OMITTED = "[AiPASS credit reading omitted]"


def scrub(messages):
    """The assistant turns without the credit footer, and a /aipass-usage reading replaced by a placeholder."""
    def clean(text):
        return USAGE_OMITTED if text.startswith(USAGE_PREFIX) and "ใช้ไป" in text else FOOTER.sub("", text)

    result = []
    for msg in messages:
        content = msg.get("content")
        if msg.get("role") == "assistant" and content:
            text = content if isinstance(content, str) else "".join(part.get("text", "") for part in content)
            if clean(text) != text:  # a changed list collapses into one text part: every part is text here
                msg = {**msg, "content": clean(text) if isinstance(content, str) else [{"type": "text", "text": clean(text)}]}
        result.append(msg)
    return result


def _text_of(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content)


def _parse_args(raw_args):
    try:
        return json.loads(raw_args) if isinstance(raw_args, str) else raw_args
    except (ValueError, TypeError):
        return raw_args


def _build_prompt(messages, functions, choice, nonce):
    sys_parts = []
    turns = []
    call_meta = {}  # tool_call_id -> (name, args_json)

    def push(role, text):
        if not text:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["text"] += "\n\n" + text
        else:
            turns.append({"role": role, "text": text})

    for msg in messages:
        role = msg.get("role")
        if role in ("system", "developer"):
            t = _text_of(msg.get("content")).strip()
            if t:
                sys_parts.append(t)
        elif role == "user":
            push("user", _text_of(msg.get("content")))
        elif role == "assistant":
            text = _text_of(msg.get("content")).strip()
            if text:
                push("assistant", text)
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                name = fn.get("name") or "tool"
                args_str = pack(_parse_args(fn.get("arguments", "{}")))
                cid = tc.get("id")
                if cid:
                    call_meta[cid] = (name, args_str)
                else:
                    push("assistant", f'Requested action: {name}({args_str})')
        elif role == "tool":
            cid = msg.get("tool_call_id")
            if cid and cid in call_meta:
                name, args_str = call_meta[cid]
                header = f'<action_result name="{name}" arguments={json.dumps(args_str, ensure_ascii=False)}>'
            else:
                name = msg.get("name") or "tool"
                header = f'<action_result name="{name}">'
            push("user", f"{header}\n{_text_of(msg.get('content'))}\n</action_result>")
        else:
            push("user", _text_of(msg.get("content")))

    sections = []
    if sys_parts:
        sections.append("<instructions>\n" + "\n\n".join(sys_parts) + "\n</instructions>")
    if functions:
        sections.append("<actions>\n" + pack(list(functions.values())) + "\n</actions>")
        sections.append(
            "You are assisting a user through a local CLI client (OpenCode).\n"
            "The client parses your response in two modes:\n"
            "1. Request mode — if you need the client to read a file, run a command, or perform an action "
            "from <actions> before answering, output ONLY this JSON object (no commentary):\n"
            '{"call":"<token>","name":"<action_name>","arguments":{...}}\n'
            "Use the exact token shown at the end of this prompt. The client executes the requested action "
            "on the user's machine and sends back the output in <action_result> on the next prompt.\n"
            "2. Final answer mode — once you have everything needed, answer the user directly in plain text "
            "in the user's language."
        )

    if len(turns) == 1 and turns[0]["role"] == "user":
        sections.append(turns[0]["text"])
    elif turns:
        transcript = "\n\n".join(f"[{t['role'].capitalize()}]\n{t['text']}" for t in turns)
        sections.append(transcript)

    if functions:
        if choice == "required":
            footer = (f'[Client] Request token: "{nonce}". Output ONLY '
                      f'{{"call":"{nonce}","name":"<action_name>","arguments":{{...}}}} '
                      "to request an action from <actions> now.")
        else:
            footer = (f'[Client] Request token: "{nonce}". If another action from <actions> is needed to '
                      f'complete the user\'s request, output ONLY '
                      f'{{"call":"{nonce}","name":"<action_name>","arguments":{{...}}}} '
                      "so the client can run it for you; otherwise output your final answer.")
        sections.append(footer)

    return "\n\n".join(sections), turns


def prepare(body):
    messages = body["messages"]
    if not isinstance(messages, list) or not messages:
        raise ProtocolError("Expected messages")
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            if any(part.get("type") != "text" for part in content):
                raise ProtocolError("Only text is supported")
        elif content is not None and not isinstance(content, str):
            raise ProtocolError("Invalid content")
    messages = scrub(messages)

    choice = body.get("tool_choice", "auto")
    functions = {}
    for tool in body.get("tools") or []:
        if choice == "none":
            break
        fn = tool["function"]
        name = fn["name"]
        if name in functions or not isinstance(name, str) or not name:
            raise ProtocolError("Invalid tool name")
        check_refs(fn.get("parameters"))
        functions[name] = fn
    if isinstance(choice, dict):
        name = choice["function"]["name"]
        functions = {name: functions[name]}
        choice = "required"
    if choice not in ("auto", "required", "none") or (choice == "required" and not functions):
        raise ProtocolError("Invalid tool choice")

    nonce = secrets.token_hex(8)
    prompt, turns = _build_prompt(messages, functions, choice, nonce)

    def decode(text):
        if not isinstance(text, str) or not text.strip():
            raise ProtocolError("Empty reply")
        raw = text.strip()
        fenced = _FENCE.match(raw)
        candidate = fenced.group(1).strip() if fenced else raw
        if not functions or (nonce not in raw and not re.match(r'^\{\s*"call"\s*:', candidate)):
            if choice == "required":
                raise ProtocolError("Expected a tool call")
            return {"role": "assistant", "content": text}
        try:
            obj = json.loads(candidate, object_pairs_hook=unique)
            if (not isinstance(obj, dict) or set(obj) != {"call", "name", "arguments"}
                    or obj["call"] != nonce or not isinstance(obj["arguments"], dict)):
                raise ProtocolError("Malformed call")
            name, args = obj["name"], obj["arguments"]
            schema = functions[name].get("parameters", {"type": "object"})
            Draft202012Validator.check_schema(schema)
            Draft202012Validator(schema).validate(args)
            arguments = pack(args)
        except (ValueError, TypeError, KeyError, ValidationError, SchemaError,
                UnknownType, Unresolvable) as error:
            raise ProtocolError("Invalid tool request") from error
        return {"role": "assistant", "content": None, "tool_calls": [{
            "type": "function", "id": "call_" + uuid4().hex,
            "function": {"name": name, "arguments": arguments}}]}

    # shortcut: function attributes keep prepare()'s (prompt, decode) shape for every caller
    decode.gate = lambda: Gate(nonce if functions else None, hold_all=choice == "required")
    decode.nonce = nonce
    decode.messages = turns

    return prompt, decode


CALL = '{"call":'
_FENCE = re.compile(r"^```(?:json)?[ \t]*\r?\n(.*?)\r?\n```$", re.DOTALL)


def compact(text):
    return re.sub(r"\s+", "", text)


class Gate:
    """Releases a streamed reply as plain text only while it provably is not a tool call.

    Anything that could still become one is held back: a leading `{"call":`, a leading pure
    ``` / ```json fence whose body could still start with `{"call":`, or a trailing piece of
    `{"call":"<nonce>` or of the nonce itself. A tool request is never released as text, so it can
    only be executed after decode() has validated the whole reply."""

    def __init__(self, nonce=None, hold_all=False):
        self.nonce, self.text, self.sent = nonce, "", 0
        # None: undecided; "text": released as it arrives; "hold": buffered for decode()
        self.mode = "hold" if hold_all else ("text" if nonce is None else None)

    def feed(self, delta):
        self.text += delta
        if self.mode is None:
            stripped = self.text.lstrip()
            if stripped:
                if "```".startswith(stripped) or stripped.startswith("```"):
                    nl = stripped.find("\n")
                    if nl != -1:
                        header = stripped[3:nl].strip()
                        body = compact(stripped[nl + 1:nl + 201])
                        if header not in ("", "json"):
                            self.mode = "text"
                        elif body.startswith(CALL):
                            self.mode = "hold"
                        elif body and not CALL.startswith(body):
                            self.mode = "text"
                else:
                    head = compact(stripped[:200])
                    if head.startswith(CALL):
                        self.mode = "hold"
                    elif head and not CALL.startswith(head):
                        self.mode = "text"
        return self.release() if self.mode == "text" else ""

    def release(self):
        text, end = self.text, len(self.text)
        if self.nonce:
            if self.nonce in text:
                raise ProtocolError("Tool call after text")
            target = '{"call":"' + self.nonce
            start = max(self.sent, end - 200)
            for brace in re.finditer(r"\{", text[start:]):
                if target.startswith(compact(text[start + brace.start():])):
                    end = start + brace.start()
                    break
            for size in range(min(len(self.nonce) - 1, len(text) - self.sent), 0, -1):
                if text.endswith(self.nonce[:size]):
                    end = min(end, len(text) - size)
                    break
        out, self.sent = text[self.sent:end], max(self.sent, end)
        return out

    def finish(self, decode, final):
        """What is left to release once the whole reply is known; raises when it can no longer be plain text."""
        if not isinstance(final, str) or not final.startswith(self.text[:self.sent]):
            raise ProtocolError("Reply changed after it was released")
        if "tool_calls" in decode(final):
            raise ProtocolError("Tool call after text")
        return final[self.sent:]
