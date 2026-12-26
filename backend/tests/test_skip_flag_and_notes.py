"""PASS 步骤也要显示 SKIP 备注；skip_blocks_flag 配置控制接口标志。"""
import pytest

from backend.models.test_case import TestStep
from backend.services.test_executor import TestExecutor


@pytest.mark.asyncio
async def test_pass_step_includes_note_from_step_details():
    ex = TestExecutor(max_workers=1)

    def ok(ctx):
        ctx.setdefault("_step_details", {})["phoenix_check"] = (
            "RS485: 板端 ttyS2 未覆盖（单板无 local echo，仅测到转换器侧）")
        return True

    step = TestStep("phoenix_check", "凤凰端子检查", ok, timeout=5,
                    required=False)
    await ex.run("t-note", [step], {})

    entry = ex.get_status("t-note")["results"][0]
    assert entry["result"] == "pass"
    assert "板端 ttyS2 未覆盖" in entry["message"]
    ex.shutdown()


def _flag_steps():
    return [
        TestStep("hdmi_camera_check", "HDMI自动识别",
                 lambda c: {"_skip": True, "message": "跳过 HDMI"},
                 timeout=5, required=False),
        TestStep("set_interface_flag", "设置接口标志",
                 lambda c: c.setdefault("flag_ran", True),
                 timeout=5, required=False),
    ]


@pytest.mark.asyncio
async def test_skip_blocks_flag_prevents_interface_flag():
    ex = TestExecutor(max_workers=1)
    ctx = {"_skip_blocks_flag": True}
    await ex.run("t-block", _flag_steps(), ctx)

    by_name = {r["step_name"]: r for r in ex.get_status("t-block")["results"]}
    assert by_name["set_interface_flag"]["result"] == "skip"
    assert "flag_ran" not in ctx
    ex.shutdown()


@pytest.mark.asyncio
async def test_skip_does_not_block_interface_flag_by_default():
    ex = TestExecutor(max_workers=1)
    ctx = {}
    await ex.run("t-noblock", _flag_steps(), ctx)

    by_name = {r["step_name"]: r for r in ex.get_status("t-noblock")["results"]}
    assert by_name["set_interface_flag"]["result"] == "pass"
    assert ctx.get("flag_ran") is True
    ex.shutdown()
