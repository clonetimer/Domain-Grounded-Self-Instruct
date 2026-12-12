"""Evidence sufficiency for three explicit synthetic hypotheses, outside L1.

Limits are part of the scenario, never default engineering thresholds.
Inputs are upstream observations for a common window, not raw telemetry.
"""
from __future__ import annotations

from decimal import Decimal
from math import isfinite
from sys import float_info

from .skill_delivery import DeliveryError

SUPPORTED = "SUPPORTED"
NOT_SUPPORTED = "NOT_SUPPORTED"
UNRESOLVED = "UNRESOLVED"
STATUS_POLICY = {
    SUPPORTED: "当前证据支持所检验的现象或候选解释，不能据此确认唯一根因。",
    NOT_SUPPORTED: "本窗具备判断条件，比较结果未支持所检验的异常，不能据此排除所有相关故障。",
    UNRESOLVED: "工作机会、有效观测或适用参考不足，当前无法完成判断。不能把无法判断记为不支持。",
}
HYPOTHESES = {
    "heater": "关断响应期限过后，指定加热器仍异常持续通电（支路功率持续超过关断上限）。",
    "solar": "太阳阵在适用的受光工况下，转换效率低于参考下限。",
    "downlink": "同一下传窗口内，实际速率低于有效请求速率，且短缺量超过容差。",
}
# A None value for a measured quantity means no valid reading in this window.
_FIELDS = {
    "heater": {
        "elapsed_s": "number", "delay_s": "number", "temp_rise_c": "number",
        "off_limit_w": "number", "power_w": "reading", "dedicated_channel": "flag",
    },
    "solar": {
        "sunlit": "flag", "comparable": "flag", "lower_bound_w": "positive_reading",
        "power_w": "reading",
    },
    "downlink": {
        "in_area": "flag", "permitted": "flag", "plan_mbps": "reading",
        "request_mbps": "reading", "actual_mbps": "reading", "tolerance_mbps": "number",
    },
}


def _validate(mechanism: str, obs: dict) -> None:
    if not isinstance(mechanism, str) or mechanism not in _FIELDS:
        raise DeliveryError("PAIRED_UNKNOWN_MECHANISM")
    spec = _FIELDS[mechanism]
    if not isinstance(obs, dict) or set(obs) != set(spec):
        raise DeliveryError("PAIRED_OBSERVATION_FIELDS")
    for key, kind in spec.items():
        value = obs[key]
        if value is None and kind != "number":
            continue
        if kind == "flag":
            valid = type(value) is bool
        else:
            valid = (type(value) in (int, float) and value >= 0
                     and value <= float_info.max and isfinite(value)
                     and (kind != "positive_reading" or value > 0))
        if not valid:
            raise DeliveryError("PAIRED_INVALID_OBSERVATION")


def _reading(name: str, value, unit: str = "") -> str:
    return f"{name}无有效记录" if value is None else f"{name}为 {value}{unit}"


def _flag(value, yes: str, no: str, unknown: str) -> str:
    return {True: yes, False: no, None: unknown}[value]


def _heater(o: dict) -> tuple[str, str]:
    temperature = "温度仍在上升" if o["temp_rise_c"] > 0 else "温度未升高"
    if o["elapsed_s"] <= o["delay_s"]:
        return UNRESOLVED, "尚未超过关断响应时限。需核对时限过后同一支路的有效功率回读，不能提前认定持续通电。"
    if o["dedicated_channel"] is not True:
        return UNRESOLVED, "通道未确认能单独反映这一路负载。需核实支路映射并取得该加热器的独立功率记录。"
    p, limit = o["power_w"], o["off_limit_w"]
    if p is None:
        return UNRESOLVED, f"{temperature}，但缺少有效功率回读。需补充响应时限后该支路的电功率，单凭温度无法判定通电状态。"
    if p > limit:
        limit_text = ("余热或其他热源可以引起温升，却不能单独解释该支路持续耗电。"
                      if o["temp_rise_c"] else "未见温升也不能推翻电功率观测。")
        return SUPPORTED, (f"响应时限已过，专用支路持续为 {p} W，超过关断上限 {limit} W，支持调查持续通电。"
                           + limit_text + "具体故障元件仍待核查。")
    thermal = "温升可能来自余热传递或其他热源，需核对邻近热源及热响应记录。" if o["temp_rise_c"] else ""
    return NOT_SUPPORTED, (f"响应时限后专用支路持续为 {p} W，未超过关断上限 {limit} W，"
                           f"本窗不支持异常持续通电。{thermal}这不排除其他时段或环节的异常。")


def _solar(o: dict) -> tuple[str, str]:
    if o["sunlit"] is not True:
        condition = "全程处于地影，没有有效日照" if o["sunlit"] is False else "日照条件未知"
        return UNRESOLVED, (f"{condition}，当前输出不能用于判定光电转换效率。"
                            "需取得有效受光窗口的输出及同工况参考，当前既不能认定效率下降，也不能判定效率正常。")
    if o["comparable"] is not True:
        return UNRESOLVED, "辐照度、入射角、阵温或工作点的可比性未成立。需补齐条件核验，不能直接用输出功率判断效率。"
    p, lower = o["power_w"], o["lower_bound_w"]
    if p is None or lower is None:
        missing = "和".join(name for name, value in (
            ("有效功率回读", p), ("适用的参考下限", lower)) if value is None)
        return UNRESOLVED, f"缺少{missing}，需补齐后才能按同一工况比较效率。"

    if p < lower:
        return SUPPORTED, (f"本窗有效受光且工况可比，功率 {p} W 低于参考下限 {lower} W，"
                           "支持进一步核查转换效率下降，尚不能认定具体退化机理。")
    return NOT_SUPPORTED, (f"在可比的受光工况下，输出 {p} W 未低于参考下限 {lower} W，"
                           "本窗不支持效率下降，不能据此排除其他工况下的异常。")


def _gap(rate, actual) -> Decimal | None:
    if rate is None or actual is None:
        return None
    return Decimal(str(rate)) - Decimal(str(actual))


def _downlink(o: dict) -> dict:
    actual, request = o["actual_mbps"], o["request_mbps"]
    plan_gap = _gap(o["plan_mbps"], actual)
    qualified = (o["in_area"] is True and o["permitted"] is True
                 and request is not None and request > 0)
    request_gap = _gap(request, actual) if qualified else None
    plan_text = ("计划差额不可计算。" if plan_gap is None else
                 f"计划减实际为 {plan_gap} Mbit/s，仅反映计划完成情况。")
    if not qualified:
        missing = []
        if o["in_area"] is not True:
            missing.append("处于可下传区域")
        if o["permitted"] is not True:
            missing.append("链路许可成立")
        if request is None or request == 0:
            missing.append("存在正值请求记录")
        code = UNRESOLVED
        reason = ("未满足或未核实的请求条件包括" + "、".join(missing)
                  + "。请求差额不可计算，不能以计划值代替有效请求。需在具备下传机会的窗口复核请求和实测速率。")
    elif actual is None:
        code, reason = UNRESOLVED, "已有有效请求，缺少同一窗口的实测速率，无法计算请求差额。"
    elif request_gap > Decimal(str(o["tolerance_mbps"])):
        code, reason = SUPPORTED, f"有效请求减实际为 {request_gap} Mbit/s，超过容差，支持本窗实际速率未达请求。"
    else:
        code, reason = NOT_SUPPORTED, f"有效请求减实际为 {request_gap} Mbit/s，未超过容差，本窗不支持所检验的短缺。"
    return {
        "status": code,
        "explanation": plan_text + reason + "据此不能认定链路吞吐能力下降。",
        "plan_gap_mbps": None if plan_gap is None else float(plan_gap),
        "request_gap_mbps": None if request_gap is None else float(request_gap),
    }


def decide(mechanism: str, obs: dict) -> dict:
    """Derive the reference from observations. There is no supplied label field."""
    _validate(mechanism, obs)
    if mechanism == "downlink":
        return _downlink(obs)
    status, explanation = (_heater if mechanism == "heater" else _solar)(obs)
    return {"status": status, "explanation": explanation}


def scenario_text(mechanism: str, obs: dict) -> str:
    """Describe the input without solution, source family, grouping or row position."""
    _validate(mechanism, obs)
    if mechanism == "heater":
        channel = _flag(obs["dedicated_channel"], "已确认功率通道仅测该加热器且覆盖其全部供电路径。",
                        "该通道不能单独反映该加热器的全部用电。", "功率通道的归属或覆盖范围尚未核实。")
        return (
            f"已要求关断加热器。观察窗起点距指令发出 {obs['elapsed_s']} s，规定响应时限 {obs['delay_s']} s。"
            f"关断功率上限 {obs['off_limit_w']} W。{channel}窗内温升 {obs['temp_rise_c']} ℃。"
            f"{_reading('全窗稳定电功率', obs['power_w'], ' W')}。"
            "只有窗起点严格超过响应时限且通道有效时，才按电功率是否超过关断上限研判。"
        )
    if mechanism == "solar":
        lighting = _flag(obs["sunlit"], "太阳阵全窗有效受光。", "太阳阵全窗处于地影。", "未提供日照记录。")
        reference = _flag(obs["comparable"], "具备", "不具备", "尚未核实是否具备")
        return (
            f"{lighting}以下可比性核验仅适用于受光时段。"
            f"辐照度、入射角、阵温与工作点{reference}可比性。"
            f"{_reading('本窗输出功率', obs['power_w'], ' W')}，"
            f"{_reading('受光工况参考功率下限', obs['lower_bound_w'], ' W')}。"
            "在有效受光且工况可比时，按输出是否严格低于参考下限判断该命题。"
        )
    area = _flag(obs["in_area"], "卫星在可下传区域内", "卫星不在可下传区域内", "下传区域覆盖情况未知")
    permission = _flag(obs["permitted"], "链路许可已成立", "链路许可未成立", "链路许可状态未知")
    return (
        f"同一窗口、同一链路，速率单位均为 Mbit/s。{area}，{permission}。"
        f"{_reading('计划速率', obs['plan_mbps'])}，"
        f"{_reading('原始请求速率', obs['request_mbps'])}，{_reading('实测速率', obs['actual_mbps'])}，"
        f"允许短缺量为 {obs['tolerance_mbps']}。只有在区域内、许可成立且原始请求速率为正数时，才将该记录视为有效请求。"
        "分别计算计划减实际、有效请求减实际，保留正负号。无有效请求时请求差额不可计算，不得用计划值填补。"
    )
