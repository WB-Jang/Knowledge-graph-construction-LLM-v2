"""회답·이유 본문에서 KG 30개 법령의 인용 조문을 뽑는 추출기 (검토용 프로토타입).

출력 단위: (법령ID, 조, 항 또는 None). 법령ID는 nodes.csv의 law_nm에서 공백을 뺀 값.
"""
from __future__ import annotations

import re

# KG 30개 법령: (KG law_nm, [정식명칭·약칭 표면형])
_LAWS = {
    "자본시장법": ["자본시장과금융투자업에관한법률", "자본시장법"],
    "신용정보법": ["신용정보의이용및보호에관한법률", "신용정보법"],
    "지배구조법": ["금융회사의지배구조에관한법률", "지배구조법", "금융사지배구조법"],
    "금융소비자보호법": ["금융소비자보호에관한법률", "금융소비자보호법", "금소법"],
    "금산법": ["금융산업의구조개선에관한법률", "금산법"],
    "금융실명법": ["금융실명거래및비밀보장에관한법률", "금융실명법", "실명법"],
    "특정금융정보법": ["특정금융거래정보의보고및이용등에관한법률", "특정금융정보법", "특금법"],
    "저축은행법": ["상호저축은행법", "저축은행법"],
    "대부업법": ["대부업등의등록및금융이용자보호에관한법률", "대부업법"],
    "보험업법": ["보험업법"],
    "은행법": ["은행법"],
    "여신전문금융업법": ["여신전문금융업법", "여전법"],
    "전자금융거래법": ["전자금융거래법", "전자금융법", "전금법"],
    "금융지주회사법": ["금융지주회사법", "금융지주법"],
    "은행업감독규정": ["은행업감독규정"],
    "저축은행업감독규정": ["상호저축은행업감독규정", "저축은행업감독규정"],
    "여신전문금융업감독규정": ["여신전문금융업감독규정"],
    "전자금융감독규정": ["전자금융감독규정"],
    "자금세탁방지업무규정": ["자금세탁방지및공중협박자금조달금지에관한업무규정", "자금세탁방지업무규정"],
    "금융기관업무위탁규정": ["금융기관의업무위탁등에관한규정", "금융기관업무위탁규정"],
}
# 시행령이 KG에 있는 법
_DECREE = {"자본시장법", "신용정보법", "지배구조법", "금융실명법", "보험업법", "은행법",
           "여신전문금융업법", "전자금융거래법", "금융지주회사법", "대부업법"}

KG_IDS = set(_LAWS) | {l + "시행령" for l in _DECREE}

_SURFACE = {}
for cid, forms in _LAWS.items():
    for f in forms:
        _SURFACE[f] = cid

ART = r"제(\d+)조(?:의(\d+))?(?:제(\d+)항)?(?:제\d+호)?(?:[가-하]목)?"
_ART_RE = re.compile(ART)
_HANG_RANGE = re.compile(r"제(\d+)항부터제(\d+)항까지")
_CONNECT = re.compile(r"^(?:,|및|또는|ㆍ|·|、|와|과|내지|이나|나|부터|까지|각호|각목|의규정|에서는|에서|에는|에따라|에따른|에의한|은|는|에|의|」|\"|\x27|‘|’|“|”|\.)*$")
_TITLE = re.compile(r"\([^()]{0,40}\)")
_ALIAS_DEF = re.compile(r"^\(이하[\"“”'‘’]?([^\"“”'‘’()]{1,15}?)[\"“”'‘’]?(?:이라|라)?(?:함|한다|칭함)?\)")


def _compact(s: str) -> str:
    s = (s or "").replace("｢", "「").replace("｣", "」")
    # 띄어쓰기로 구분된 상대 참조(법/영/시행령/규정 제N조)를 표지로 바꿔 둔다
    s = re.sub(r"(?<![가-힣A-Za-z0-9」])(시행령|법|영|규정)\s*(?=제\s*\d+\s*조)",
               lambda m: {"시행령": "⟦영⟧", "영": "⟦영⟧", "법": "⟦법⟧", "규정": "⟦규⟧"}[m.group(1)], s)
    return re.sub(r"\s+", "", s)


def _gap_ok(g: str) -> bool:
    g = _TITLE.sub("", g)
    return len(g) <= 8 and bool(_CONNECT.match(g))


def extract(text: str) -> list[tuple[str, str, str | None]]:
    t = _compact(text)
    dyn: dict[str, str | None] = {}          # 문서 내 '이하 ~' 약칭 → 법령ID(KG 밖이면 None)
    out: list[tuple[str, str, str | None]] = []
    seen: set = set()

    # 토큰: 「…」 법령명, 등록 표면형, 같은 법/동법, 같은 조, 조문
    surf = sorted(_SURFACE, key=len, reverse=True)
    i, cur_law, last_end, last_art = 0, None, -10**9, None

    def law_at(pos):
        # 「…」 형식
        if t.startswith("「", pos):
            j = t.find("」", pos)
            if j < 0:
                return None
            name = t[pos + 1:j]
            dec = False
            if name.endswith("시행령"):
                name, dec = name[:-3], True
            cid = _SURFACE.get(name)
            end = j + 1
            if t.startswith("시행령", end):
                dec, end = True, end + 3
            return ("LAW", (cid + "시행령" if dec and cid in _DECREE else (None if dec else cid)) if cid else None, end)
        for key in sorted(dyn, key=len, reverse=True):
            if t.startswith(key, pos):
                end = pos + len(key)
                lid = dyn[key]
                if t.startswith("시행령", end) and lid and not lid.endswith("시행령"):
                    return ("LAW", lid + "시행령" if lid in _DECREE else None, end + 3)
                return ("LAW", lid, end)
        for s in surf:
            if t.startswith(s, pos):
                cid, end = _SURFACE[s], pos + len(s)
                if t.startswith("시행령", end):
                    return ("LAW", cid + "시행령" if cid in _DECREE else None, end + 3)
                return ("LAW", cid, end)
        base0 = cur_law[:-3] if cur_law and cur_law.endswith("시행령") else cur_law
        if cur_law:
            for s, kind in (("⟦영⟧", "dec"), ("⟦법⟧", "law"), ("⟦규⟧", "rule")):
                if t.startswith(s, pos):
                    end = pos + len(s)
                    if kind == "dec":
                        return ("LAW", base0 + "시행령" if base0 in _DECREE else None, end)
                    if kind == "law":
                        return ("LAW", base0, end)
                    return ("LAW", cur_law if cur_law.endswith("규정") else None, end)
        for s in ("같은법률", "동법률", "같은법", "동법", "이법"):
            if t.startswith(s, pos):
                end = pos + len(s)
                base = cur_law[:-3] if cur_law and cur_law.endswith("시행령") else cur_law
                if t.startswith("시행령", end):
                    return ("LAW", base + "시행령" if base in _DECREE else None, end + 3)
                return ("LAW", cur_law, end)
        if t.startswith("같은영", pos) or t.startswith("동시행령", pos) or t.startswith("같은시행령", pos):
            k = 3 if t.startswith("같은영", pos) else (4 if t.startswith("동시행령", pos) else 5)
            return ("LAW", cur_law, pos + k)
        return None

    while i < len(t):
        tok = law_at(i)
        if tok:
            _, lid, end = tok
            k0 = end
            while k0 < len(t) and t[k0] in "」’'\"”":
                k0 += 1
            m = _ALIAS_DEF.match(t[k0:])
            if m:
                end = k0
            if m:
                dyn[m.group(1)] = lid
                end += m.end()
            cur_law, last_end, last_art = lid, end, None
            i = end
            continue
        if t.startswith("같은조", i) and last_art and cur_law:
            m = re.match(r"같은조제(\d+)항", t[i:])
            if m:
                key = (cur_law, last_art, f"제{m.group(1)}항")
                if key not in seen:
                    seen.add(key)
                    out.append(key)
                last_end = i + m.end()
                i = last_end
                continue
        m = _ART_RE.match(t, i)
        if m:
            gap = t[last_end:i] if 0 <= last_end <= i else "x"
            if cur_law and (gap == "" or _gap_ok(gap)):
                art = f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "")
                hangs = [f"제{m.group(3)}항"] if m.group(3) else [None]
                r = _HANG_RANGE.match(t, m.start() + len(f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "")))
                if r:
                    a, b = int(r.group(1)), int(r.group(2))
                    if 0 < b - a < 10:
                        hangs = [f"제{k}항" for k in range(a, b + 1)]
                for h in hangs:
                    key = (cur_law, art, h)
                    if key not in seen:
                        seen.add(key)
                        out.append(key)
                last_art, last_end = art, (r.end() if r else m.end())
                i = last_end
                continue
            i = m.end()
            continue
        i += 1
    return [o for o in out if o[0] in KG_IDS]
