"""Regional application catalog for the ADP CLI."""

from dataclasses import dataclass


PARSE_APP_ID = "ootb_k7m2x9p4v1n8w3q6r5t0y2b4"
DOMESTIC_BILLS_APP_ID = "ootb_v9x2y5z8a1b4c7d0e3f6h9j1k4m7"
DEFAULT_PARSE_MODE = "fast_vlm"
HEADER_FOOTER_MODES = ("agentic", "agentic_v2")
RECOGNIZE_MODES = (DEFAULT_PARSE_MODE, "agentic", "agentic_v2", "thai_ocr")
DEFAULT_SYNC_SECONDS = 300
DEFAULT_WAIT_SECONDS = 900

WORKFLOW_TEMPLATE_IDS = {
    "financial_report_extraction": "wftp_app_y6p2m8q4v1c9t3x7n5r0h2k6",
    "finance_payable": "wftp_app_n8q4v2m7x5p1r9t6c3a0b8d2",
    "expense_reimbursement": "wftp_app_h3k9s1v6p4x8q2m7c5t0a9r1",
}


@dataclass(frozen=True)
class Preset:
    key: str
    app_id: str
    zh: str
    en: str
    regions: tuple[str, ...] = ("cn", "global")


# Published application IDs also used in the Node MCP v2 catalog.
COMMON_PRESETS = (
    Preset("overseas-invoice", "ootb_r3s6t9u2v5w8x1y4z7a0b3c6d9e2", "海外发票和收据（国际通用高速版）", "Overseas invoices and receipts (global high-speed)"),
    Preset("southeast-asia-invoice", "ootb_u2v5w8x1y4z7a0b3c6d9e2f5g8", "海外发票和收据（东南亚版）", "Southeast Asian invoices and receipts"),
    Preset("overseas-invoice-standard", "ootb_a3f8h1j5k9n2p7q4w6x0y3b5c8d1", "海外发票和收据（标准版）", "Overseas invoices and receipts (standard)"),
    Preset("purchase-order", "ootb_m9n2p5q8r1t4v7w0x3y6z9a2b5", "采购订单", "Purchase orders"),
)
CARD_PRESETS = (
    Preset("bank-card", "ootb_c2h5k8n1p4q7r0t3v6w9x2y5z8", "银行卡", "Bank cards", ("cn",)),
    Preset("hk-macao-permit", "ootb_n2m5n8p1q4r7t0v3w6x9y2z5a8b1c", "港澳通行证", "Hong Kong and Macao travel permits", ("cn",)),
    Preset("organization-code-certificate", "ootb_k8m2n5p1q4r7t0v3w6x9y2z5a8b4", "组织机构代码证", "Organization code certificates", ("cn",)),
    Preset("id-card", "ootb_b7k2m5n8p1q4r7t0v3w6x9y2z5", "身份证", "Chinese ID cards", ("cn",)),
    Preset("household-register", "ootb_l5k8n1p4q7r0t3v6w9x2y5z8a1b7", "户口本", "Household registration books", ("cn",)),
    Preset("chinese-passport", "ootb_h5m8n1p4q7r0t3v6w9x2y5z8a1b4", "中国护照", "Chinese passports", ("cn",)),
    Preset("vehicle-registration", "ootb_j2k5n8p1q4r7t0v3w6x9y2z5a8b1", "行驶证", "Vehicle registration certificates", ("cn",)),
    Preset("bank-account-permit", "ootb_e5k8n1p4q7r0t3v6w9x2y5z8a1b", "开户许可证", "Bank account opening permits", ("cn",)),
    Preset("driver-license", "ootb_f2m5n8p1q4r7t0v3w6x9y2z5a8b", "驾驶证", "Driver's licenses", ("cn",)),
    Preset("business-license", "ootb_g8k2n5p1q4r7t0v3w6x9y2z5a8b", "营业执照", "Business licenses", ("cn",)),
    Preset("vehicle-conformity-certificate", "ootb_d9m2p5q8r1t4v7w0x3y6z9a2b5c", "车辆合格证", "Vehicle conformity certificates", ("cn",)),
)
CHINA_PRESETS = (
    Preset("domestic-bills", DOMESTIC_BILLS_APP_ID, "国内通用票据", "Domestic general bills", ("cn",)),
    *CARD_PRESETS,
)


def presets_for_region(region):
    if region == "cn":
        return COMMON_PRESETS + CHINA_PRESETS
    return COMMON_PRESETS


def resolve_extract_app(value, region):
    value = value.strip()
    if not value:
        raise ValueError("--app requires a preset key or application ID")
    for preset in COMMON_PRESETS + CHINA_PRESETS:
        if value in (preset.key, preset.app_id):
            if "global" not in preset.regions and region != "cn":
                if region == "global":
                    raise ValueError(f"Preset {preset.key!r} is available only in China")
                raise ValueError(f"Confirm China as the region to use preset {preset.key!r}")
            return preset.app_id
    return value
