"""ConfigService unit tests"""
import pytest
import sys
from pathlib import Path

web_dir = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(web_dir))


class TestConfigService:
    """ConfigService 配置解析测试"""

    @pytest.fixture
    def cs(self):
        from backend.services.config_service import ConfigService
        return ConfigService()

    def test_get_test_types(self, cs):
        """获取测试类型列表"""
        types = cs.get_test_types()
        assert len(types) >= 5
        type_keys = [t["type"] for t in types]
        assert "se9_interface_test" in type_keys
        assert "se9_aging_test" in type_keys
        assert "evb_interface_test" in type_keys
        assert "evb_aging_test" in type_keys
        assert "se9_mac_check" in type_keys

    def test_test_type_labels(self, cs):
        """测试类型标签正确"""
        types = {t["type"]: t["label"] for t in cs.get_test_types()}
        assert "SE9" in types["se9_interface_test"]
        assert "EVB" in types["evb_interface_test"]
        assert "MAC" in types["se9_mac_check"]

    def test_get_product_models(self, cs):
        """产品型号列表"""
        models = cs.get_product_models()
        assert len(models) >= 2
        model_names = [m["model"] for m in models]
        assert "SE9" in model_names
        assert "EVB" in model_names

    def test_get_test_cases_se9(self, cs):
        """SE9 接口测试用例"""
        cases = cs.get_test_cases("se9_interface_test")
        assert len(cases) >= 20
        case_names = [c["name"] for c in cases]
        assert "chip_type_check" in case_names
        assert "burn_emmc" in case_names
        assert "led_check" in case_names

    def test_get_test_cases_evb(self, cs):
        """EVB 接口测试用例"""
        cases = cs.get_test_cases("evb_interface_test")
        assert len(cases) >= 10
        case_names = [c["name"] for c in cases]
        assert "mcu_uart_check" in case_names
        assert "pcie_check" in case_names

    def test_get_test_cases_aging(self, cs):
        """老化测试用例（SoC_aging_test）"""
        cases = cs.get_test_cases("se9_aging_test")
        assert len(cases) >= 5
        case_names = [c["name"] for c in cases]
        assert "run_aging_test" in case_names

    def test_disabled_cases(self, cs):
        """禁用的测试用例标记正确"""
        cases = cs.get_test_cases("se9_interface_test")
        # 配置会随产品演进：4g_check 在 [SE9_interface_test] 已启用，其余保持禁用
        enabled_map = {c["name"]: c["enabled"] for c in cases}
        for name in ("drive_check", "5g_check", "wifi_check", "bluetooth_check"):
            assert enabled_map.get(name) is False, f"{name} should be disabled"
        assert enabled_map.get("4g_check") is True, "4g_check should be enabled in SE9 interface config"

    def test_se13_sdcard_case_enabled_and_timeout(self, cs):
        """SE13 必须能展示 sdcard_check，并使用 ini 的 120s 超时"""
        cases = {c["name"]: c for c in cs.get_test_cases("se13_interface_test")}
        assert cases["sdcard_check"]["enabled"] is True
        assert cases["sdcard_check"]["group"] == "外设自动检查"
        steps = cs.build_test_steps("se13_interface_test", "SE13", {"params": {}})
        step = next(s for s in steps if s.name == "sdcard_check")
        assert step.timeout == 120

    def test_se13_5g_bluetooth_disabled_until_scripts_exist(self, cs):
        """SE13 5G/蓝牙暂无脚本，先不在目录/执行中启用；工单 true 也不能带进来。"""
        names = {c["name"] for c in cs.get_test_cases("se13_interface_test")}
        assert "5g_check" not in names
        assert "bluetooth_check" not in names
        steps = cs.build_test_steps("se13_interface_test", "SE13", {
            "params": {"test_options": {"5g_check": True, "bluetooth_check": True}},
        })
        step_names = {s.name for s in steps}
        assert "5g_check" not in step_names
        assert "bluetooth_check" not in step_names

    def test_se13_task_test_options_override_profile(self, cs):
        """手动集群/Qt 下发的 test_options 必须覆盖 profile。"""
        steps = cs.build_test_steps("se13_interface_test", "SE13", {
            "params": {
                "profile": "SE13 S64-A0-A3-10",
                "test_options": {"usb_check": False, "4g_check": True},
            },
        })
        names = {s.name for s in steps}
        assert "usb_check" not in names       # profile 默认 true，被任务 false 覆盖
        assert "4g_check" in names            # profile 默认 false，被任务 true 覆盖

    def test_get_templates(self, cs):
        """模板数据"""
        templates = cs.get_product_templates()
        assert len(templates["test_case_names"]) >= 30
        assert len(templates["test_type_suffixes"]) == 3
        assert len(templates["script_cmd_templates"]) >= 10
        # 验证模板包含脚本命令
        for name, cmd in templates["script_cmd_templates"].items():
            assert "exec_cmd" in cmd
            assert "pass_flag" in cmd
            assert "fail_flag" in cmd

    def test_get_script_cmd_config(self, cs):
        """脚本命令配置（指定测试类型）"""
        cfg = cs.get_script_cmd_config("se9_interface_test")
        assert len(cfg) >= 10
        # 验证关键字段
        for section, items in cfg.items():
            assert "exec_cmd" in items
            assert "pass_flag" in items

    def test_get_fw_version_config(self, cs):
        """固件版本配置"""
        cfg = cs.get_fw_version_config("se9_interface_test")
        assert len(cfg) >= 5  # 至少有多个版本

    def test_validate_product_model(self, cs):
        """产品型号数据校验"""
        # 空数据
        errors = cs._validate_product_model({})
        assert len(errors) > 0

        # 缺少必要字段
        errors = cs._validate_product_model({
            "product_name": "TEST",
            "display_label": "",
            "test_types": [],
        })
        assert len(errors) > 0

        # 完整的有效数据
        errors = cs._validate_product_model({
            "product_name": "TEST",
            "display_label": "TEST测试",
            "test_types": [{
                "type_key": "test_interface_test",
                "label": "TEST 接口测试",
                "category": "test",
                "test_cases": [{
                    "name": "chip_type_check",
                    "enabled": True,
                    "script_cmd": {
                        "exec_cmd": "./test.sh",
                        "pass_flag": "PASS",
                        "fail_flag": "FAIL",
                        "case_timeout": 120,
                    }
                }]
            }]
        })
        assert len(errors) == 0

    def test_validate_invalid_product_name(self, cs):
        """产品名称格式校验"""
        errors = cs._validate_product_model({
            "product_name": "TEST MODEL",
            "display_label": "test",
            "test_types": [{
                "type_key": "test_type",
                "label": "test",
                "category": "test",
                "test_cases": [{
                    "name": "test",
                    "enabled": True,
                    "script_cmd": {
                        "exec_cmd": "./test.sh",
                        "pass_flag": "PASS",
                        "fail_flag": "FAIL",
                        "case_timeout": 120,
                    }
                }]
            }]
        })
        assert len(errors) > 0

    def test_validate_no_enabled_cases(self, cs):
        """没有启用的测试用例"""
        errors = cs._validate_product_model({
            "product_name": "TEST",
            "display_label": "test",
            "test_types": [{
                "type_key": "test_type",
                "label": "test",
                "category": "test",
                "test_cases": []
            }]
        })
        assert len(errors) > 0

    def test_validate_empty_script_cmd(self, cs):
        """脚本命令为空"""
        errors = cs._validate_product_model({
            "product_name": "TEST",
            "display_label": "test",
            "test_types": [{
                "type_key": "test_type",
                "label": "test",
                "category": "test",
                "test_cases": [{
                    "name": "test",
                    "enabled": True,
                    "script_cmd": {
                        "exec_cmd": "",
                        "pass_flag": "",
                        "fail_flag": "",
                        "case_timeout": 120,
                    }
                }]
            }]
        })
        assert len(errors) > 0