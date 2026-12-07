"""직접 만든/파인튜닝한 모델을 붙이는 예시 엔진.
config.json에서 "engine": "custom" 으로 바꾸면 이 클래스가 사용됨.
chat(system, user, schema) -> str 만 지키면 내부는 무엇이든 가능 (HF, ONNX, 자체 모델 등)."""
import json
from engines import Engine


class MyEngine(Engine):
    def __init__(self, base_model, lora_path="", max_new_tokens=512, **_):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.tok = AutoTokenizer.from_pretrained(base_model)
        self.model = AutoModelForCausalLM.from_pretrained(base_model, torch_dtype=torch.bfloat16, device_map="auto")
        if lora_path:  # LoRA 어댑터 적용
            from peft import PeftModel
            self.model = PeftModel.from_pretrained(self.model, lora_path)
        self.model.eval()
        self.max_new_tokens = max_new_tokens

    def chat(self, system, user, schema=None):
        import torch
        if schema:
            user += "\n\n다음 JSON 스키마에 맞는 JSON 객체만 출력:\n" + json.dumps(schema, ensure_ascii=False)
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        ids = self.tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt",
                                           enable_thinking=False).to(self.model.device)
        with torch.no_grad():
            out = self.model.generate(ids, max_new_tokens=self.max_new_tokens, do_sample=False)
        return self.tok.decode(out[0, ids.shape[1]:], skip_special_tokens=True)
