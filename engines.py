"""요약 엔진 모음. 모든 엔진은 chat(system, user, schema) -> str 하나만 구현하면 됨.
config.json의 "engine" 값만 바꾸면 교체되고, type="custom"이면 직접 만든 클래스를 불러옴."""
import importlib, json, os, re, shutil, subprocess, sys, time
import requests


class Engine:
    name = "엔진"

    def chat(self, system, user, schema=None):
        raise NotImplementedError

    def ping(self):
        """사용 가능한지 점검. 문제가 있으면 안내 문구, 괜찮으면 None"""
        return None

    def json(self, system, user, schema):
        txt = self.chat(system, user, schema)
        txt = re.sub(r"(?s)<think>.*?</think>", "", txt)  # 추론 모델의 think 블록 제거
        m = re.search(r"\{.*\}", txt, re.S)
        return json.loads(m.group(0) if m else txt)


def _key(api_key="", api_key_env=""):
    return api_key or os.environ.get(api_key_env, "")


def _ollama_exe():
    cands = [shutil.which("ollama"), os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
             r"C:\Program Files\Ollama\ollama.exe"]
    return next((c for c in cands if c and os.path.exists(c)), None)


class OllamaEngine(Engine):
    name = "Ollama"

    def __init__(self, model, host="http://localhost:11434", think=None, timeout=300, **_):
        self.model, self.host, self.think, self.timeout = model, host.rstrip("/"), think, timeout

    missing_model = False

    def _tags(self):
        return [m["name"] for m in requests.get(f"{self.host}/api/tags", timeout=3).json().get("models", [])]

    def ensure_server(self):
        """Ollama가 꺼져 있으면 자동으로 켬. 문제가 있으면 안내 문구"""
        try:
            self._tags()
            return None
        except Exception:
            pass
        exe = _ollama_exe()
        if not exe:
            return "Ollama가 설치되어 있지 않습니다. 'AI 연결 도우미'에서 설치 없이 쓰는 무료 Gemini를 연결하세요."
        flags = 0x08000000 if sys.platform == "win32" else 0  # 콘솔 창 없이
        subprocess.Popen([exe, "serve"], creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(15):
            time.sleep(1)
            try:
                self._tags()
                return None
            except Exception:
                pass
        return "Ollama를 시작하지 못했습니다. Ollama 앱을 직접 실행하거나 'AI 연결 도우미'에서 Gemini를 연결하세요."

    def has_model(self, tags):
        return self.model in tags or f"{self.model}:latest" in tags or \
            (":" not in self.model and any(t.split(":")[0] == self.model for t in tags))

    def ping(self):
        """꺼져 있으면 자동으로 켜 보고, 모델이 없으면 '자동 받기' 안내"""
        self.missing_model = False
        if (err := self.ensure_server()):
            return err
        if not self.has_model(self._tags()):
            self.missing_model = True
            return f"AI 모델({self.model})이 아직 없습니다. 아래 '⬇ AI 모델 자동 받기'를 누르면 위젯이 받아 줍니다."
        return None

    def pull(self, model=None, progress=None):
        """모델 다운로드 (명령 프롬프트 없이). progress(퍼센트, 상태)"""
        model = model or self.model
        if (err := self.ensure_server()):
            raise RuntimeError(err)
        with requests.post(f"{self.host}/api/pull", json={"model": model, "stream": True}, stream=True,
                           timeout=(10, None)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                if d.get("error"):
                    raise RuntimeError(d["error"])
                if progress and d.get("total"):
                    progress(int(d.get("completed", 0) * 100 / d["total"]), d.get("status", ""))
        self.model = model

    def chat(self, system, user, schema=None):
        body = {"model": self.model, "stream": False, "options": {"temperature": 0.2},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if schema:
            body["format"] = schema  # Ollama structured output
        if self.think is not None:
            body["think"] = self.think
        r = requests.post(f"{self.host}/api/chat", json=body, timeout=self.timeout)
        r.raise_for_status()
        return r.json()["message"]["content"]


class OpenAICompatEngine(Engine):
    """OpenAI, LM Studio, vLLM 등 /v1/chat/completions 호환 서버"""
    name = "OpenAI"

    def ping(self):
        return None if self.key or "api.openai.com" not in self.url else "OpenAI API 키가 없습니다. 설정 → 요약 엔진에서 입력하세요."
    def __init__(self, model, base_url="https://api.openai.com/v1", api_key="", api_key_env="", timeout=300, **_):
        self.model, self.url, self.timeout = model, base_url.rstrip("/") + "/chat/completions", timeout
        self.key = _key(api_key, api_key_env)

    def chat(self, system, user, schema=None):
        body = {"model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}
        r = requests.post(self.url, json=body, timeout=self.timeout, headers={"Authorization": f"Bearer {self.key}"})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


class GeminiEngine(Engine):
    name = "Gemini"

    API = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, model="auto", api_key="", api_key_env="GEMINI_API_KEY", timeout=300, **_):
        self.model, self.timeout = model, timeout
        self.key = _key(api_key, api_key_env)

    def ping(self):
        return None if self.key else "Gemini 키가 없습니다. 'AI 연결 도우미'에서 무료 키를 연결하세요."

    def _resolve(self):
        """model="auto": 지금 쓸 수 있는 최신 Flash 모델을 자동 선택 (모델 이름이 바뀌어도 동작)"""
        if self.model != "auto":
            return self.model
        r = requests.get(f"{self.API}/models", params={"key": self.key, "pageSize": 200}, timeout=15)
        r.raise_for_status()
        names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        bad = ("lite", "image", "tts", "exp", "preview", "live", "audio", "thinking")
        flash = [n for n in names if "flash" in n and not any(b in n for b in bad)] or \
                [n for n in names if "flash" in n] or names

        def ver(n):
            v = re.findall(r"\d+(?:\.\d+)?", n)
            return float(v[0]) if v else 0
        self.model = max(flash, key=ver)
        return self.model

    def chat(self, system, user, schema=None):
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}]}
        if schema:
            body["generationConfig"] = {"responseMimeType": "application/json"}
            body["contents"][0]["parts"][0]["text"] += "\n\nJSON 스키마:\n" + json.dumps(schema, ensure_ascii=False)
        r = requests.post(f"{self.API}/models/{self._resolve()}:generateContent",
                          params={"key": self.key}, json=body, timeout=self.timeout)
        r.raise_for_status()
        return "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])


class AnthropicEngine(Engine):
    name = "Claude"

    def ping(self):
        return None if self.key else "Claude API 키가 없습니다. 설정 → 요약 엔진에서 입력하세요."

    def __init__(self, model, api_key="", api_key_env="ANTHROPIC_API_KEY", max_tokens=4096, timeout=300, **_):
        self.model, self.max_tokens, self.timeout = model, max_tokens, timeout
        self.key = _key(api_key, api_key_env)

    def chat(self, system, user, schema=None):
        if schema:
            user += "\n\n다음 JSON 스키마에 맞는 JSON 객체만 출력:\n" + json.dumps(schema, ensure_ascii=False)
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=self.timeout,
                          headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                          json={"model": self.model, "max_tokens": self.max_tokens, "system": system,
                                "messages": [{"role": "user", "content": user}]})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json()["content"])


ENGINES = {"ollama": OllamaEngine, "openai": OpenAICompatEngine, "anthropic": AnthropicEngine, "gemini": GeminiEngine}


def make_engine(cfg, name=None):
    """엔진 생성 (name 생략 시 현재 선택된 요약 엔진). "none"이면 None (요약 없이 메일만 표시)"""
    name = name or cfg["engine"]
    c = dict(cfg["engines"].get(name, {"type": "none"}))
    t = c.pop("type")
    if t == "none":
        return None
    if c.pop("keyring", False) and not c.get("api_key"):  # 설정창에서 입력한 API 키
        from paths import KR_SERVICE, get_keyring
        c["api_key"] = get_keyring().get_password(KR_SERVICE, f"engine:{name}") or ""
    if t == "custom":
        mod = importlib.import_module(c.pop("module"))
        return getattr(mod, c.pop("class"))(**c)
    return ENGINES[t](**c)


ENGINE_LABEL = {"ollama": "Ollama", "anthropic": "Claude API", "openai": "OpenAI API", "gemini": "Gemini",
                "lmstudio": "LM Studio"}


def pick_engine(cfg, prefer=None):
    """쓸 수 있는 엔진 고르기: 고른 엔진 -> 요약 엔진 -> Gemini -> Ollama -> Claude -> OpenAI 순서로,
    키가 있고 실행 중인 첫 번째. (엔진, 이름, 고른 엔진을 못 써서 바꿨는지)"""
    order = []
    for k in (prefer if prefer not in (None, "auto") else None, cfg.get("engine"), "gemini", "ollama", "anthropic",
              "openai", "lmstudio"):
        if k and k != "none" and k not in order and k in cfg.get("engines", {}):
            order.append(k)
    first_err = None
    for k in order:
        try:
            eng = make_engine(cfg, k)
        except Exception as e:
            first_err = first_err or str(e)
            continue
        if eng is None:
            continue
        err = eng.ping()
        if not err:
            return eng, ENGINE_LABEL.get(k, k), bool(prefer not in (None, "auto") and k != prefer)
        first_err = first_err or err
    raise RuntimeError("연결된 AI가 없습니다. 우클릭 → 🧰 기능 → 🧠 AI 연결에서 Gemini 무료 키를 넣어 주세요.")


def pick_translator(cfg, prefer=None):
    """번역용 엔진: 직접 고른 엔진이 있으면 그것, 없으면 번역을 잘하는 Gemini·Claude·OpenAI 중 키가 있는 것 먼저.
    셋 다 없으면 요약 엔진(Ollama 등)"""
    if prefer in (None, "auto"):
        for k in ("gemini", "anthropic", "openai"):
            try:
                eng = make_engine(cfg, k) if k in cfg.get("engines", {}) else None
            except Exception:
                continue
            if eng is not None and not eng.ping():
                return eng
    return pick_engine(cfg, prefer)[0]
