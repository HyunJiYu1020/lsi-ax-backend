"""가공용 코드 실행(QUERY.md 9절) — 모델이 쓴 파이썬을 서버와 분리된 프로세스에서 돌린다.

여기서 도는 코드는 믿지 않는다. 그래서 코드가 닿을 수 있는 것은 넘겨받은 입력 파일과 출력 폴더뿐이다.

 - 네트워크: 전부 막는다(외부 · 이 서버의 API · DB 포트 모두).
 - 파일: 인터프리터와 작업 폴더만 읽고, 출력 폴더에만 쓴다. .env · 소스 · 홈 폴더는 읽지 못한다.
 - 환경변수: 비우고 시작한다(DB 주소 · 모델 키가 넘어가지 않는다).
 - 시간 · 크기: 벽시계 · CPU 시간, 파일 하나 크기, 출력 전체 크기 · 개수에 상한이 있다.

격리는 운영체제가 한다(SANDBOX_BACKEND). 파이썬 안에서 import나 내장 함수를 막는 방식은 우회되므로 쓰지 않는다.

 - seatbelt: macOS sandbox-exec. 개발용이다 — 메모리 상한을 걸 수 없다.
 - container: docker · podman(--network none --read-only). 운영용이다.
 - off(기본): 실행하지 않는다.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from app.shared.core.config import settings

# resource는 macOS · 리눅스에만 있다. Windows에서도 서버가 떠야 하므로 없으면 None으로 두고,
# 쓰는 곳(seatbelt — macOS 전용)에서만 부른다.
try:
    import resource
except ImportError:
    resource = None


class SandboxUnavailable(RuntimeError):
    """격리 수단이 꺼져 있거나 이 서버에 없다 — 격리 없이 대신 실행하지 않는다."""


@dataclass(frozen=True)
class Limits:
    wall_seconds: float = 20.0
    cpu_seconds: int = 15
    file_bytes: int = 20 * 1024 * 1024  # 파일 하나
    out_bytes: int = 30 * 1024 * 1024  # 출력 폴더 전체
    out_files: int = 10
    text_chars: int = 20_000  # stdout · stderr 각각
    memory_mb: int = 512  # container만 지킨다
    pids: int = 64  # container만 지킨다


@dataclass
class SandboxResult:
    ok: bool
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    # 출력 폴더에 남은 파일(이름 → 내용). 상한을 넘은 것은 dropped에 이름과 이유만 남긴다.
    files: dict[str, bytes] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)


def backend() -> str:
    return settings.sandbox_backend


def available() -> bool:
    kind = backend()
    if kind == "seatbelt":
        return sys.platform == "darwin" and Path(_SEATBELT).exists()
    if kind == "container":
        return bool(settings.sandbox_image) and shutil.which(settings.sandbox_runtime) is not None
    return False


_SEATBELT = "/usr/bin/sandbox-exec"


def _python() -> str:
    """seatbelt에서 쓸 인터프리터. 비우면 서버 가상환경의 바탕 인터프리터(표준 라이브러리만)다 —
    서버 가상환경 자체는 쓰지 않는다(DB 드라이버 · 앱 코드가 같이 딸려 온다).
    링크를 풀지 않은 경로로 실행한다 — 가상환경은 실행 경로 옆의 pyvenv.cfg로 자기 라이브러리를 찾는다."""
    return os.path.abspath(settings.sandbox_python or sys._base_executable)


def _read_roots(python: str) -> str:
    """인터프리터가 읽어야 하는 폴더 — 바탕 인터프리터의 설치 폴더와, 가상환경이면 그 가상환경 폴더."""
    real = Path(os.path.realpath(python))
    roots = [str(real.parent.parent), str(Path(python).parent.parent.resolve())]
    return " ".join(f'(subpath "{_q(r)}")' for r in dict.fromkeys(roots))


# 그림 글꼴 — 한글이 깨지지 않게 macOS에 있는 한글 글꼴을 쓴다. 컨테이너 쪽은 이미지에 같은 설정을 넣는다(sandbox/matplotlibrc).
MATPLOTLIBRC = "font.family: AppleGothic\naxes.unicode_minus: False\n"
# PDF 글꼴 — PDF 라이브러리는 글꼴 파일을 직접 읽는다. 코드가 경로를 짐작하지 않게 환경 변수 KOREAN_FONT로 알려 준다.
# 컨테이너 경로는 이미지에 깐 fonts-nanum의 자리다(sandbox/Dockerfile).
KOREAN_FONT = {
    "seatbelt": "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    "container": "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
}


def _q(path: str) -> str:
    if '"' in path or "\\" in path:
        raise SandboxUnavailable(f"경로에 따옴표 · 역슬래시가 있어 격리 규칙을 쓸 수 없다: {path}")
    return path


def seatbelt_profile(work: str, python: str) -> str:
    """기본은 전부 거부다. 허용은 인터프리터 실행 · 읽기(시스템 라이브러리, 인터프리터, 작업 폴더) ·
    쓰기(출력 폴더 · 임시 폴더)뿐이라 네트워크와 다른 프로그램 실행은 규칙이 없어 막힌다.
    file-read-metadata는 경로 확인(stat)에 필요하다 — 파일이 있는지는 보이지만 내용과 폴더 목록은 읽지 못한다.
    mime.types는 표준 라이브러리 mimetypes가 있으면 반드시 여는 파일이다(엑셀 쓰기가 거친다)."""
    return f"""(version 1)
(deny default)
(allow process-fork)
(allow process-exec (literal "{_q(python)}") (literal "{_q(os.path.realpath(python))}"))
(allow sysctl-read)
(allow file-read-metadata)
(allow file-read* (literal "/") (subpath "/usr/lib") (subpath "/usr/share") (subpath "/System")
  (subpath "/private/var/db/dyld") (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")
  (subpath "/Library/Fonts") (literal "/private/etc/apache2/mime.types") {_read_roots(python)} (subpath "{_q(work)}"))
(allow file-write* (subpath "{_q(work)}/out") (subpath "{_q(work)}/tmp") (literal "/dev/null"))
"""


def container_argv(work: str, limits: Limits) -> list[str]:
    """컨테이너 실행 인자. 네트워크 없음 · 루트 파일시스템 읽기 전용 · 권한 전부 내림 · 일반 사용자."""
    return [
        settings.sandbox_runtime, "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--user", "65534:65534",
        "--pids-limit", str(limits.pids), "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m",
        "--cpus", "1", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
        "-v", f"{work}/in:/work/in:ro", "-v", f"{work}/main.py:/work/main.py:ro", "-v", f"{work}/out:/work/out:rw",
        "-w", "/work/out", "-e", "HOME=/tmp", "-e", "MPLBACKEND=Agg", "-e", "MPLCONFIGDIR=/tmp",
        "-e", f"KOREAN_FONT={KOREAN_FONT['container']}",
        settings.sandbox_image, "python", "-I", "/work/main.py",
    ]


def _rlimits(limits: Limits):
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))
        resource.setrlimit(resource.RLIMIT_FSIZE, (limits.file_bytes, limits.file_bytes))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def _clip(data: bytes, n: int) -> str:
    text = data.decode("utf-8", errors="replace")
    return text if len(text) <= n else text[:n] + f"\n… (뒤 {len(text) - n}자 생략)"


def _collect(out: Path, limits: Limits) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    dropped: list[str] = []
    total = 0
    for p in sorted(out.rglob("*")):
        name = str(p.relative_to(out))
        # 링크는 따라가지 않는다 — 출력 폴더 밖(서버 파일)을 가리키게 만들어 내용을 빼내는 길이다.
        if p.is_symlink() or not p.is_file():
            if p.is_symlink():
                dropped.append(f"{name}: 링크는 가져오지 않는다")
            continue
        size = p.stat().st_size
        if len(files) >= limits.out_files:
            dropped.append(f"{name}: 파일은 {limits.out_files}개까지다")
        elif total + size > limits.out_bytes:
            dropped.append(f"{name}: 출력 전체 크기 상한({limits.out_bytes // 1024 // 1024}MB)을 넘는다")
        else:
            files[name] = p.read_bytes()
            total += size
    return files, dropped


def run(code: str, inputs: dict[str, bytes] | None = None, limits: Limits = Limits()) -> SandboxResult:
    """code를 격리된 프로세스에서 한 번 돌린다. 입력은 ../in/<이름>으로 읽고, 결과 파일은 현재 폴더에 쓴다.
    작업 폴더는 끝나면 지운다 — 결과 파일은 내용째 돌려준다."""
    if not available():
        raise SandboxUnavailable(f"코드 실행이 꺼져 있거나 쓸 수 없다(SANDBOX_BACKEND={backend()}).")
    work = Path(os.path.realpath(tempfile.mkdtemp(prefix="slsi-sbx-")))
    try:
        (work / "in").mkdir()
        (work / "out").mkdir()
        # 임시 폴더: 라이브러리가 쓰는 캐시 · 설정 자리다. 결과로 돌려주지 않는다.
        (work / "tmp").mkdir()
        (work / "tmp" / "matplotlibrc").write_text(MATPLOTLIBRC, encoding="utf-8")
        for name, data in (inputs or {}).items():
            if Path(name).name != name:
                raise ValueError(f"입력 파일 이름에 경로를 쓸 수 없다: {name}")
            (work / "in" / name).write_bytes(data)
        (work / "main.py").write_text(code, encoding="utf-8")
        if backend() == "seatbelt":
            python = _python()
            argv = [_SEATBELT, "-p", seatbelt_profile(str(work), python), python, "-I", str(work / "main.py")]
            preexec = _rlimits(limits)
        else:
            os.chmod(work, 0o755)
            os.chmod(work / "in", 0o755)
            os.chmod(work / "main.py", 0o644)
            os.chmod(work / "out", 0o777)  # 컨테이너 안의 일반 사용자가 쓴다
            argv, preexec = container_argv(str(work), limits), None
        tmp = str(work / "tmp")
        env = {
            "PATH": "/usr/bin:/bin", "HOME": tmp, "TMPDIR": tmp, "MPLBACKEND": "Agg", "MPLCONFIGDIR": tmp,
            "KOREAN_FONT": KOREAN_FONT["seatbelt"],
        }
        proc = subprocess.Popen(
            argv, cwd=work / "out", env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True, preexec_fn=preexec,
        )
        timed_out = False
        try:
            out, err = proc.communicate(timeout=limits.wall_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            # 자식이 띄운 프로세스까지 같이 끝낸다(start_new_session으로 묶어 둔 그룹).
            try:
                if hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:  # Windows에는 프로세스 그룹 종료가 없다 — 그 프로세스만 끝낸다
                    proc.kill()
            except ProcessLookupError:
                pass
            out, err = proc.communicate()
        files, dropped = _collect(work / "out", limits)
        return SandboxResult(
            ok=not timed_out and proc.returncode == 0, exit_code=None if timed_out else proc.returncode,
            stdout=_clip(out, limits.text_chars), stderr=_clip(err, limits.text_chars), timed_out=timed_out,
            files=files, dropped=dropped,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
