"""Render the five README figures offline from public evidence and design notes."""
import argparse
import csv
import os
from collections import Counter
from functools import lru_cache
from pathlib import Path
from statistics import mean

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets"
INK, MUTED, RULE = "#132C43", "#475F72", "#D3DFE7"
ORANGE, TEAL, RED, GREEN = "#BB5114", "#007A80", "#B32E42", "#137349"
PALE, AQUA, ROSE, MINT = "#F1F5F9", "#E4F5F4", "#FDEDEF", "#E6F6ED"
WHITE = "#FFFFFF"
WIDTH, HEIGHT, S = 1200, 670, 2
COLORS = {1: ORANGE, 3: TEAL}


def read(name):
    with (ROOT / "evidence" / name).open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def check(ok, message):
    if not ok:
        raise ValueError(message)


@lru_cache(maxsize=2)
def sample(path):
    return ImageFont.truetype(str(path), 32)


@lru_cache(maxsize=None)
def has_glyph(path, char):
    face = sample(path)
    return bytes(face.getmask(char)) != bytes(face.getmask("\U0010ffff"))


class Figure:
    def __init__(self, fonts, tag, title):
        self.fonts = fonts
        self.image = Image.new("RGB", (WIDTH*S, HEIGHT*S), WHITE)
        self.draw = ImageDraw.Draw(self.image)
        self.labels = []
        self.text(44, 42, "SNAPSHOT    /    " + tag, 19, TEAL, True)
        self.text(44, 97, title, 36, INK, True)
        self.line(44, 140, 1156, 140)

    @lru_cache(maxsize=64)
    def font(self, bold, size):
        return ImageFont.truetype(str(self.fonts[int(bold)]), size*S)

    def text(self, x, y, value, size=23, color=INK, bold=False, align="l", width=None):
        pos = (round(x*S), round(y*S))
        options = dict(font=self.font(bold, size), anchor=align+"m")
        for char in set(value) - {" "}:
            check(has_glyph(self.fonts[int(bold)], char), f"Unsupported glyph: {char!r}")
        box = self.draw.textbbox(pos, value, **options)
        a, b, c, d = box
        check(0 <= a < c <= WIDTH*S and 0 <= b < d <= HEIGHT*S, f"Clipped: {value}")
        check(width is None or c-a <= width*S, f"Too wide: {value}")
        for left, top, right, bottom in self.labels:
            check(c <= left or a >= right or b >= bottom or d <= top, f"Overlap: {value}")
        self.labels.append(box)
        self.draw.text(pos, value, fill=color, **options)

    def line(self, x, y, end, bottom, color=RULE, weight=1):
        self.draw.line((x*S, y*S, end*S, bottom*S), fill=color, width=weight*S)

    def box(self, x, y, w, h, fill, radius=10):
        self.draw.rounded_rectangle((x*S, y*S, (x+w)*S, (y+h)*S),
                                    radius=radius*S, fill=fill)

    def arrow(self, x, end, y):
        self.line(x, y, end-9, y, MUTED, 2)
        self.draw.polygon([(end*S, y*S), ((end-12)*S, (y-7)*S),
                           ((end-12)*S, (y+7)*S)], fill=MUTED)

    def save(self, name, note):
        self.line(44, 602, 1156, 602)
        self.text(44, 632, note, 20, MUTED, width=1110)
        self.image.save(OUT / (name + ".png"))
        print(name, self.image.size)


def architecture(fonts):
    f = Figure(fonts, "ARCHITECTURE", "기획서 저장은 백엔드가, 변경 판단은 모델 서버가 맡는다")
    for x, w, label, desc, sub in [
        (44, 216, "React", "대화와 사진 입력", "광고 후보 선택"),
        (366, 296, "FastAPI", "기획서 · 작업 상태 관리", "원본과 결과 저장"),
        (770, 386, "Model Server", "최신 상태를 받아 변경분 반환", "세션 상태를 직접 저장하지 않음"),
    ]:
        focus = x == 770
        f.box(x, 174, w, 154, TEAL if focus else PALE)
        for dy, value, size in [(34, label, 27), (82, desc, 21), (119, sub, 20)]:
            f.text(x+w/2, 174+dy, value, size, WHITE if focus else INK, dy == 34, "m", w-12)
    for x, protocol in [(260, "REST"), (662, "gRPC")]:
        f.text(x+53, 223, protocol, 21, MUTED, True, "m")
        f.arrow(x+10, x+96, 258)
    f.line(963, 327, 963, 361, TEAL, 3)
    f.line(310, 361, 963, 361, TEAL, 3)
    for x, center, kind, engine, work, result in [
        (44, 310, "기획 대화", "vLLM  ·  Qwen3-4B", "답변에서 기획 정보를 구조화해 추출", "서버가 발화·필드를 검증하고 다음 질문 결정"),
        (614, 885, "이미지 편집", "OpenAI Image Edit", "원본 사진과 기획을 바탕으로 후보별 편집", "서버가 크기와 형식을 맞춰 PNG 한 장 반환"),
    ]:
        f.line(center, 361, center, 389, TEAL, 3)
        f.box(x, 387, 542, 187, AQUA)
        f.text(x+22, 417, kind+"   /   HTTP", 19, TEAL, True)
        f.text(x+22, 462, engine, 28, INK, True)
        f.text(x+22, 507, work, 21, width=499)
        f.text(x+22, 545, result, 21, width=499)
    f.save("architecture", "FastAPI와 모델 서버는 gRPC로 업무 요청을 주고받고, 모델 서버는 각 추론 서비스에 HTTP로 요청한다.")


def comparison(fonts, batches):
    rows = [r for r in batches if r["phase"] == "measure"]
    check(Counter(r["concurrency"] for r in rows) == {"1": 10, "3": 10}, "Expected ten pairs")
    check(all(r["batch_ok"] == "True" for r in rows), "Review unsuccessful batches")
    avg = {(n, field): mean(float(r[field]) for r in rows if int(r["concurrency"]) == n)
           for n in COLORS for field in ("first_s", "total_s")}
    reduction = 100 * (1-avg[3, "total_s"]/avg[1, "total_s"])
    f = Figure(fonts, "CONCURRENCY", f"세 장 완료 시간은 평균 {reduction:.2f}% 감소했다")
    f.text(44, 177, "프로젝트 종료 후 개인 검증   ·   로컬 gRPC   ·   고정 1초 지연 Mock HTTP   ·   조건별 10회", 22, MUTED)
    left, unit = 278, 222
    for i in range(8):
        x = left + unit*i/2
        f.line(x, 221, x, 536, MUTED if not i else RULE)
        f.text(x, 563, f"{i/2:g}", 19, MUTED, align="m")
    f.text(1155, 562, "초", 20, MUTED, align="r")
    for y, field, title in [(262, "total_s", "세 장 완료"), (437, "first_s", "첫 응답")]:
        f.text(44, y+32, title, 24, INK, True)
        for n, offset in [(1, 0), (3, 65)]:
            value = avg[n, field]
            size = value * unit
            check(0 < value <= 3.5, "Adjust comparison axis")
            f.text(258, y+offset, f"동시성 {n}", 20, COLORS[n], True, "r")
            f.box(left, y+offset-19, size, 38, COLORS[n], 0)
            f.text(left+size+15, y+offset, f"{value:.3f}초", 25, COLORS[n], True)
    delta = (avg[3, "first_s"] - avg[1, "first_s"])*1000
    change = "늦었다" if delta >= 0 else "빨랐다"
    f.save("concurrency_comparison", f"동시성 3의 첫 응답은 평균 {abs(delta):.1f} ms {change}.     ·     합성 이미지와 로컬 Mock으로 측정한 결과")


def timeline(fonts):
    data = [r for r in read("concurrency_timeline.csv") if r["phase"] == "measure"]
    first = min(int(r["pair"]) for r in data)
    rows = {(int(r["concurrency"]), int(r["direction"])): r for r in data if int(r["pair"]) == first}
    check(len(rows) == 6, "Missing timeline entries")
    f = Figure(fonts, "REQUEST TIMELINE", "동시에 보낸 세 요청, 실제 편집 구간은 어떻게 달랐나")
    f.text(44, 177, f"본 측정  ·  {first}번째 쌍", 21, MUTED, True)
    f.box(377, 170, 37, 15, MUTED, 2)
    f.text(427, 177, "Mock HTTP 처리", 20, MUTED)
    f.box(624, 170, 15, 15, INK, 8)
    f.text(651, 177, "gRPC 응답 완료", 20, MUTED)
    f.text(1155, 177, "공통 시작점 기준 (초)", 20, MUTED, align="r")
    left, unit = 214, 165
    for tick in range(8):
        x = left+tick*unit/2
        f.line(x, 248, x, 569)
        f.text(x, 222, f"{tick/2:g}", 19, MUTED, align="m")
    f.text(942, 222, "HTTP 시작 – 종료", 19, MUTED, True, "m")
    f.text(1111, 222, "완료", 19, MUTED, True, "m")
    f.line(44, 409, 1156, 409)
    for n, start in [(1, 277), (3, 449)]:
        color = COLORS[n]
        f.text(44, start+48, f"동시성 {n}", 22, color, True)
        for i, letter in enumerate("ABC", 1):
            y = start + (i-1)*48
            r = rows[n, i]
            a, b, c = (float(r[k]) for k in ("api_start_s", "api_end_s", "completed_s"))
            check(0 <= a < b <= c <= 3.5, "Unexpected timing")
            f.text(177, y, letter, 21, INK, True, "m")
            f.box(left+a*unit, y-10, (b-a)*unit, 20, color, 3)
            f.line(left+b*unit, y, left+c*unit, y, INK, 2)
            f.box(left+c*unit-6, y-6, 12, 12, INK, 6)
            f.text(942, y, f"{a:.3f} – {b:.3f}", 22, INK, False, "m")
            f.text(1111, y, f"{c:.3f}", 22, color, True, "m")
    f.save("concurrency_timeline", "출처   concurrency_timeline.csv   ·   A, B, C는 후보 식별자이며 행 순서는 완료 순위와 무관하다.")

def planning(fonts):
    rows = {r["case"]: r for r in read("planning_summary.csv")}
    f = Figure(fonts, "PLANNING VALIDATION", "같은 모델 제안도 사용자 답변에 따라 다르게 처리했다")
    for y, name in [(270, "사용자 입력"), (353, "Mock 모델 제안"), (431, "서버 판단"), (524, "반영 결과")]:
        f.text(45, y, name, 21, MUTED, True)
    for case, x, color, fill in [("2b", 250, RED, ROSE), ("4", 715, GREEN, MINT)]:
        row = rows[case]
        accepted = case == "4"
        check(row["result"] == "PASS" and row["mock_suggestion"] == "혜택 없음"
              and row["applied" if accepted else "blocked"] == "혜택"
              and row["to_step"] == ("분위기" if accepted else "혜택"), "Review planning inputs")
        center = x+220
        f.box(x, 166, 440, 56, fill)
        f.text(center, 193, f"CASE {case}", 24, color, True, "m")
        user = "사용자가 혜택 부재를 명시" if accepted else "사진 업로드 알림 문장"
        f.text(center, 270, user, 24, INK, True, "m")
        f.line(x, 312, x+440, 312)
        f.text(center, 353, "제공 " + row["mock_suggestion"], 24, INK, False, "m")
        f.line(x, 393, x+440, 393)
        f.text(center, 431, "명시적인 답변" if accepted else "명시적인 답변이 아님", 23, INK, False, "m")
        f.box(x, 478, 440, 93, fill)
        result = "반영 허용  ·  분위기 질문으로 진행" if accepted else "반영 차단  ·  혜택 질문 유지"
        f.text(center, 524, result, 23, color, True, "m", 424)
    f.save("planning_validation", "같은 서버의 두 입력 사례   ·   시작 단계와 Mock 제안은 동일   ·   기획서 변경분과 다음 질문을 검증")


def model(fonts):
    # Static facts from the public team commit linked in README, not memory telemetry.
    f = Figure(fonts, "MODEL SELECTION", "문맥 길이를 유지하며 모델과 GPU 메모리 한도를 조정했다")
    f.box(44, 168, 1112, 69, PALE)
    f.text(600, 202, "NVIDIA L4      /      Context Length  12,288 토큰      /      최대 동시 시퀀스  1", 23, INK, True, "m")
    phases = [
        ("01   부족 기록", "Qwen3-8B", "0.85", "KV Cache 0.68 GiB 부족", ORANGE),
        ("02   한도 조정", "Qwen3-8B", "0.90", "메모리 예산 상향", MUTED),
        ("03   기본 모델 변경", "Qwen3-4B", "0.80", "가중치 부담 완화가 목표", TEAL),
    ]
    for i, (stage, model_name, limit, desc, color) in enumerate(phases):
        x = 44 + i*390
        f.line(x, 281, x+332, 281, color, 4)
        f.text(x+166, 319, stage, 22, color, True, "m")
        f.text(x+166, 371, model_name, 30, INK, True, "m")
        f.text(x+166, 424, "GPU 메모리 사용 한도", 20, MUTED, False, "m")
        f.text(x+166, 477, limit, 44, color, True, "m")
        f.text(x+166, 550, desc, 22, RED if not i else INK, True, "m", 330)
        if i < 2:
            f.arrow(x+337, x+385, 374)
    f.save("model_selection", "한도는 엔진 설정값이며 실제 VRAM 점유율과 다르다. 4B 전환 후 정확도와 실제 GPU 메모리 절감률은 미측정이다.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    folder = Path(os.environ.get("WINDIR", ".")) / "Fonts"
    parser.add_argument("--regular", type=Path, default=folder / "malgun.ttf")
    parser.add_argument("--bold", type=Path, default=folder / "malgunbd.ttf")
    args = parser.parse_args()
    fonts = (args.regular, args.bold)
    if not all(p.is_file() for p in fonts):
        parser.error("Specify Korean TrueType fonts with --regular and --bold")
    for path in fonts:
        face = ImageFont.truetype(str(path), 32)
        check(len({bytes(face.getmask(c)) for c in "한글검증"}) == 4, "Missing Hangul glyphs")
    OUT.mkdir(exist_ok=True)
    architecture(fonts)
    comparison(fonts, read("concurrency_benchmark.csv"))
    timeline(fonts)
    planning(fonts)
    model(fonts)


if __name__ == "__main__":
    main()
