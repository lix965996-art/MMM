"""skill_crypto stub — 所有 skill 文件已解密为明文，直接读取"""
from pathlib import Path
from typing import Optional


def decrypt_skill_md(skills_dir: Path, skill_name: str, license_key: Optional[str] = None) -> Optional[str]:
    p = Path(skills_dir) / skill_name / "SKILL.md"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return None


def decrypt_skill_file_to_memory(enc_path: Path, license_key: Optional[str] = None) -> Optional[bytes]:
    plain = Path(str(enc_path).replace(".enc", ""))
    if plain.exists():
        return plain.read_bytes()
    return None


def decrypt_file(src: Path, key: bytes) -> bytes:
    plain = Path(str(src).replace(".enc", ""))
    if plain.exists():
        return plain.read_bytes()
    raise FileNotFoundError(f"Decrypted file not found: {plain}")


def decrypt_skills_to_workspace(*args, **kwargs):
    pass


def encrypt_bytes(*args, **kwargs):
    pass


def encrypt_file(*args, **kwargs):
    pass


def encrypt_skills_dir(*args, **kwargs):
    pass


def decrypt_dk_from_transport(*args, **kwargs):
    return None


def encrypt_dk_for_transport(*args, **kwargs):
    return b""


def is_encrypted_skills(skills_dir: Path) -> bool:
    return False


def set_decrypt_key(*args, **kwargs):
    pass


def get_decrypt_key(*args, **kwargs):
    return None


def clear_decrypt_key():
    pass
