"""LLM 埋点回调单测：结构化日志应包含输入摘要与输出；llm_runs 表仍为纯元数据。"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from app.llm.callback import LLMRunCallbackHandler


def test_callback_records_input_summary_and_output(monkeypatch):
    captured = {}

    def fake_write(event):
        captured.update(event)

    monkeypatch.setattr("app.llm.callback.write_llm_event", fake_write)
    monkeypatch.setattr(
        "app.llm.callback._save_run", lambda **kwargs: None
    )  # 跳过写库：本用例只验证日志字段

    handler = LLMRunCallbackHandler()
    messages = [
        SystemMessage(content="你是简历解析专家"),
        HumanMessage(content="简历文本：" + "x" * 2000),
    ]
    handler.on_chat_model_start({}, messages, run_id="r1")
    result = LLMResult(
        generations=[[ChatGeneration(message=AIMessage(content="y" * 3000))]],
        llm_output={"token_usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}},
    )
    handler.on_llm_end(result, run_id="r1")

    assert captured["status"] == "success"
    # 输入摘要：包含首条消息，超长被截断并标注
    assert captured["input_summary"].startswith("你是简历解析专家")
    assert "截断" in captured["input_summary"]
    # 输出：截断存储
    assert captured["output"].startswith("yyy")
    assert len(captured["output"]) < 3000
    assert captured["total_tokens"] == 150


def test_callback_error_keeps_input_summary(monkeypatch):
    captured = {}
    monkeypatch.setattr("app.llm.callback.write_llm_event", lambda e: captured.update(e))
    monkeypatch.setattr("app.llm.callback._save_run", lambda **kwargs: None)

    handler = LLMRunCallbackHandler()
    handler.on_chat_model_start({}, [HumanMessage(content="简历文本：[PHONE_1]")], run_id="r2")
    handler.on_llm_error(RuntimeError("boom"), run_id="r2")

    assert captured["status"] == "error"
    assert captured["error_type"] == "unknown"
    assert captured["input_summary"] == "简历文本：[PHONE_1]"
    assert captured["output"] is None
