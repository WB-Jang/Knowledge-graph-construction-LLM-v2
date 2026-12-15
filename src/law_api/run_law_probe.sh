#!/usr/bin/env bash
# run_law_probe.sh — Ubuntu(또는 WSL)에서 law_api_probe.py를 실행한다.
#
# 사용:
#   bash run_law_probe.sh                 # OC를 화면에 표시하지 않고 입력받음
#   LAW_OC=발급받은OC값 bash run_law_probe.sh
#
# 결과: 이 스크립트와 같은 폴더의 law_api_probe_out/
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROBE="$DIR/law_api_probe.py"

if [[ ! -f "$PROBE" ]]; then
  echo "law_api_probe.py가 $DIR 에 없습니다. 두 파일을 같은 폴더에 두세요." >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3가 없습니다. 설치: sudo apt update && sudo apt install -y python3" >&2
  exit 1
fi

PYV="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'; then
  echo "Python $PYV 입니다. 3.8 이상이 필요합니다." >&2
  exit 1
fi

if [[ -z "${LAW_OC:-}" ]]; then
  read -r -s -p "OC 값을 입력하세요 (API인증키관리에 표시된 값): " LAW_OC
  echo
fi
LAW_OC="$(printf '%s' "$LAW_OC" | tr -d '[:space:]')"   # 공백·줄바꿈(CR 포함) 제거
if [[ -z "$LAW_OC" ]]; then
  echo "OC 값이 비어 있습니다." >&2
  exit 1
fi
if ! LC_ALL=C grep -qE '^[A-Za-z0-9._-]+$' <<<"$LAW_OC"; then
  echo "OC 값에 영문·숫자 이외의 문자가 섞여 있습니다." >&2
  echo "한/영 키를 영문으로 바꾼 뒤 다시 실행하세요(입력 중 지운 한글의 일부가 남는 경우가 많습니다)." >&2
  echo "확실하게 하려면: LAW_OC=값 bash run_law_probe.sh" >&2
  exit 1
fi

# 네트워크 사전 점검: law.go.kr에 닿는지만 확인한다(인증과 무관).
if [[ -z "${LAW_SKIP_NETCHECK:-}" ]] && command -v curl >/dev/null 2>&1; then
  code="$(curl -s -o /dev/null -m 15 -w '%{http_code}' https://www.law.go.kr/ || true)"
  if [[ "$code" == "000" ]]; then
    echo "www.law.go.kr에 연결되지 않습니다. 네트워크·프록시·방화벽을 확인하세요." >&2
    exit 1
  fi
  echo "law.go.kr 연결 확인 (HTTP $code) · Python $PYV"
fi

export LAW_OC
export PYTHONIOENCODING=utf-8
cd "$DIR"
python3 "$PROBE"

echo
echo "요약: $DIR/law_api_probe_out/summary.txt"
