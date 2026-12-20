"""Make the base-solver runners work on Windows (no SIGPROF timer there).
Run from the ramsey_base_solver folder:  python fix_windows_timer.py"""
import re
HAS = 'hasattr(signal, "SIGPROF")'
for name in ("l1_runner.py", "l2_runner.py"):
    t = open(name, encoding="utf-8").read()
    if HAS in t:
        print(name, "already fixed"); continue
    t = re.sub(r'^(\s*)(signal\.signal\(signal\.SIGPROF, _on_budget\))\n\1(signal\.setitimer\(signal\.ITIMER_PROF, .*\))$',
               lambda m: f'{m[1]}if {HAS}:  # Linux/macOS only; on Windows the program watches ctx.time_left()\n{m[1]}    {m[2]}\n{m[1]}    {m[3]}',
               t, count=1, flags=re.M)
    t = re.sub(r'^(\s*)(signal\.setitimer\(signal\.ITIMER_PROF, 0\))$',
               lambda m: f'{m[1]}if {HAS}:\n{m[1]}    {m[2]}', t, count=1, flags=re.M)
    open(name, "w", encoding="utf-8").write(t)
    print(name, "fixed")
