"""planner: turns "grade + goal" into a learning plan and today's timetable.

Input  (/data/tsukue/profile.json, edited from the parent page):
  {"grade": 4, "goal": "school" | "exam" | "both", "weak": ["算数"],
   "interests": ["Roblox"], "minutes_per_day": 90, "publisher": "東京書籍"}
Output:
  /data/tsukue/plan.json      -- weekly plan: which unit each subject is on, school vs exam
  /data/tsukue/app/schedule.json -- today's periods (read by lesson_sched)

Grounding: curriculum/g<grade>.json lists the units of the national course of study
(and typical exam-prep units). The AI only orders and mixes these units; it does not
invent the syllabus. If no AI is reachable, a rule-based plan is built from the same list.
Run:  python3 planner.py            (normally triggered from the parent page)
"""
import json, os, time, datetime
from common import event, cfg

BASE = "/data/tsukue"
PROFILE = f"{BASE}/profile.json"
PLAN = f"{BASE}/plan.json"
SCHEDULE = f"{BASE}/app/schedule.json"
HERE = os.path.dirname(os.path.abspath(__file__))

def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return default

def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

def school_month_index():
    """Japanese school year starts in April: April=0 ... March=11."""
    return (datetime.date.today().month - 4) % 12

def rule_plan(profile, cur):
    """No-AI plan: walk each subject's school units in order, matched to the school year,
    and add exam units on top when the goal includes exam prep."""
    m = school_month_index()
    goal = profile.get("goal", "both")
    weak = set(profile.get("weak", []))
    subjects = []
    for subj, units in cur["school"].items():
        i = min(len(units) - 1, m * len(units) // 12)
        item = {"subject": subj, "school_unit": units[i], "review_unit": units[i - 1] if i else ""}
        pin = cfg("PIN_UNITS", {}).get(subj)     # e.g. units with hand-made slide decks
        if pin:
            item["school_unit"] = pin
        if goal in ("exam", "both") and subj in cur.get("exam", {}):
            ex = cur["exam"][subj]
            item["exam_unit"] = ex[min(len(ex) - 1, m * len(ex) // 12)]
        item["weight"] = 2 if subj in weak else 1
        subjects.append(item)
    return {"source": "rule", "subjects": subjects}

def ai_plan(profile, cur):
    """Ask the AI to order/mix the units. Uses ai_bridge's helpers if a key is present."""
    import ai_bridge_client as ab           # thin client, see below
    prompt = (
        "小学生の家庭学習の計画を作ってください。出力はJSONのみ。\n"
        f"学年: {profile.get('grade')}年、目標: {profile.get('goal')}（school=学校の授業, exam=中学受験, both=両方）、"
        f"苦手: {'、'.join(profile.get('weak', [])) or 'なし'}、教科書: {profile.get('publisher', '不明')}、"
        f"今は学校年度の{school_month_index() + 1}か月目（4月=1）。\n"
        "単元は次のリストからだけ選ぶこと（作らない）:\n" + json.dumps(cur, ensure_ascii=False) +
        '\n形式: {"subjects":[{"subject":"算数","school_unit":"…","review_unit":"…","exam_unit":"…","weight":1}]}'
        "\nルール: 学校の進み具合に合う単元を school_unit に、1つ前の単元を review_unit に。"
        "受験が目標なら exam_unit も入れる。苦手科目は weight を2に。"
    )
    text = ab.ask(prompt, max_tokens=1500)
    import re
    d = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    d["source"] = "ai"
    return d

def today_schedule(profile, plan):
    """Build today's periods from the plan. Alternates school / exam / review so a day
    is never only memorising. Science & social studies always get slides (see ai_bridge)."""
    total = int(profile.get("minutes_per_day", 90))
    per = 20 if total < 60 else 25 if total < 100 else 30
    n = max(1, total // (per + 5))
    pool = []
    for s in sorted(plan["subjects"], key=lambda x: -x.get("weight", 1)):
        for _ in range(s.get("weight", 1)):
            pool.append((s["subject"], s["school_unit"], "school"))
        if s.get("exam_unit"):
            pool.append((s["subject"], s["exam_unit"], "exam"))
        if s.get("review_unit"):
            pool.append((s["subject"], s["review_unit"], "review"))
    day = datetime.date.today().toordinal()
    pool = pool[day % len(pool):] + pool[:day % len(pool)]     # rotate daily
    periods, used = [], set()
    for subj, topic, mode in pool:
        if subj in used and len(used) < len(plan["subjects"]):
            continue
        used.add(subj)
        periods.append({"subject": subj, "topic": topic, "mode": mode, "minutes": per})
        if len(periods) >= n:
            break
    # exam prep must appear every day when it is part of the goal
    if profile.get("goal") in ("exam", "both") and not any(p["mode"] == "exam" for p in periods):
        weak = set(profile.get("weak", []))
        exams = [x for x in pool if x[2] == "exam"]
        ex = next((x for x in exams if x[0] in weak), exams[0] if exams else None)   # weak subject first
        if ex:
            # replace a period that is not a weak subject (keep the weak-subject lesson)
            idx = next((i for i in range(len(periods) - 1, -1, -1) if periods[i]["subject"] not in weak), len(periods) - 1)
            periods[idx] = {"subject": ex[0], "topic": ex[1], "mode": "exam", "minutes": per}
    return {"break_minutes": 5, "periods": periods}

def main():
    profile = load(PROFILE, {"grade": 4, "goal": "both", "weak": [], "minutes_per_day": 90})
    cur = load(os.path.join(HERE, "curriculum", f"g{int(profile.get('grade', 4))}.json"), None)
    if cur is None:
        event("planner", "plan_fail", reason=f"no curriculum file for grade {profile.get('grade')}")
        return
    try:
        plan = ai_plan(profile, cur)
    except Exception as e:                  # no key / network / bad JSON -> rule-based
        event("planner", "ai_plan_fail", error=str(e)[:120])
        plan = rule_plan(profile, cur)
    plan.update(t=time.time(), grade=profile.get("grade"), goal=profile.get("goal"))
    save(PLAN, plan)
    sched = today_schedule(profile, plan)
    save(SCHEDULE, sched)
    event("planner", "plan_ready", source=plan["source"], grade=plan["grade"], goal=plan["goal"],
          periods=[f"{p['subject']}:{p['topic']}({p['mode']})" for p in sched["periods"]])

if __name__ == "__main__":
    main()
