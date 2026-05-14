"""license_guard stub — 激活系统已移除，始终返回已激活"""
from typing import Tuple


def check_license_local(is_desktop: bool) -> bool:
    return True


def verify_license_online(license_key: str, machine_id: str, is_desktop: bool) -> Tuple[bool, str, str]:
    return True, "OK", ""


def apply_dk_from_verify(dk_encrypted: str, license_key: str):
    pass
