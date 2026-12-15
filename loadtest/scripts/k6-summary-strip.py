#!/usr/bin/env python3
"""k6 --summary-export 에서 setup_data.tokens 를 걷어내고 개수만 tokens_removed 로 남긴다(loadtest/captures.md §세션 뒤 정리).

k6 setup 이 VU 에 넘긴 사용자 JWT 450개가 요약 JSON 에 그대로 실린다. 만료됐어도 자격증명 모양이고 파일 용량의 대부분이다.
러너(d078-s3-run.sh · d129-run.sh)가 요약을 회수한 직후에 부른다. 손 절차로 두었더니 D-124 기록(2026-12-08)에서 빠뜨렸다.
배열 부분만 바꾸고 다른 바이트는 둔다(2026-10-26 · 2026-12-08 pruned.tsv 와 같은 형식). 이미 걷어낸 파일은 그대로 둔다.

  python3 loadtest/scripts/k6-summary-strip.py <summary.json>...
"""
import json
import re
import sys

TOKENS = re.compile(r'"tokens":\s*\[[^\]]*\]')


def strip(raw):
    """(새 본문, 걷어낸 개수). tokens 가 없으면 (원문, None)."""
    tokens = (json.loads(raw).get("setup_data") or {}).get("tokens")
    if not isinstance(tokens, list):
        return raw, None
    matches = TOKENS.findall(raw)
    if len(matches) != 1:
        raise ValueError(f'"tokens" 배열이 {len(matches)}개다')
    new = TOKENS.sub(f'"tokens_removed": {len(tokens)}', raw)
    if "tokens" in json.loads(new)["setup_data"]:
        raise ValueError("바꾼 뒤에도 setup_data.tokens 가 남았다")
    return new, len(tokens)


def main(paths):
    failed = 0
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                raw = handle.read()
            new, count = strip(raw)
        except (OSError, ValueError) as error:
            print(f"!! 토큰 제거 실패 {path}: {error}")
            failed += 1
            continue
        if count is None:
            continue
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(new)
        print(f"  요약 JSON 토큰 {count}개 제거: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
