#!/usr/bin/env python3
"""Read-only source audit. Does not import or execute upstream code."""

import ast
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args], text=True
    ).strip()


def tree(relative):
    return ast.parse((ROOT / relative).read_text(), filename=relative)


def source(relative):
    return (ROOT / relative).read_text()


def class_fields(relative, class_name):
    cls = next(
        n for n in tree(relative).body
        if isinstance(n, ast.ClassDef) and n.name == class_name
    )
    return {
        n.target.id for n in cls.body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
    }


def run():
    lock = json.loads((ROOT / "upstream-lock.json").read_text())
    repositories = []
    for repo in lock["repositories"]:
        path = ROOT / repo["path"]
        commit = git(path, "rev-parse", "HEAD")
        clean = not git(path, "status", "--porcelain")
        assert commit == repo["commit"], repo["name"] + " revision changed"
        assert clean, repo["name"] + " has local modifications"
        repositories.append({
            "name": repo["name"], "commit": commit,
            "matches_lock": True, "working_tree_clean": clean,
        })

    s = "upstream/shinkaevolve/"
    o = "upstream/openevolve/"
    e = "upstream/skydiscover/"
    anchors = {
        "shinka_async_runner": (s + "shinka/core/async_runner.py", "ShinkaEvolveRunner"),
        "shinka_bandit": (s + "shinka/llm/prioritization.py", "AsymmetricUCB"),
        "shinka_prompt_evolution": (s + "shinka/core/prompt_evolver.py", "SystemPromptEvolver"),
        "shinka_correctness_output": (s + "shinka/core/wrap_eval.py", "save_json_results"),
        "openevolve_database": (o + "openevolve/database.py", "ProgramDatabase"),
        "openevolve_model_pool": (o + "openevolve/llm/ensemble.py", "LLMEnsemble"),
        "openevolve_evaluator": (o + "openevolve/evaluator.py", "Evaluator"),
        "evox_controller": (e + "skydiscover/search/evox/controller.py", "CoEvolutionController"),
        "evox_strategy_validator": (e + "skydiscover/search/evox/database/search_strategy_evaluator.py", "evaluate"),
        "evox_seed_strategy": (e + "skydiscover/search/evox/database/initial_search_strategy.py", "EvolvedProgramDatabase"),
        "evox_strategy_scorer": (e + "skydiscover/search/evox/utils/search_scorer.py", "LogWindowScorer"),
    }
    parsed = {}
    for key, (path, symbol) in anchors.items():
        nodes = list(ast.walk(tree(path)))
        assert any(
            isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == symbol for n in nodes
        ), key
        parsed[key] = {"file": path, "symbol": symbol, "present": True}

    shinka_bridge = e + "skydiscover/extras/external/shinkaevolve_backend.py"
    imported = {
        (n.module, a.name) for n in ast.walk(tree(shinka_bridge))
        if isinstance(n, ast.ImportFrom) for a in n.names
    }
    exports = source(s + "shinka/core/__init__.py")
    missing_module = (
        ("shinka.core.runner", "EvolutionConfig") in imported
        and not (ROOT / s / "shinka/core/runner.py").exists()
    )
    missing_export = (
        ("shinka.core", "AsyncEvolutionRunner") in imported
        and "AsyncEvolutionRunner" not in exports
        and "ShinkaEvolveRunner" in exports
    )

    oe_bridge = e + "skydiscover/extras/external/openevolve_backend.py"
    assigned = {
        t.attr for n in ast.walk(tree(oe_bridge)) if isinstance(n, ast.Assign)
        for t in n.targets if isinstance(t, ast.Attribute)
        and isinstance(t.value, ast.Name) and t.value.id == "oe"
    }
    fields = class_fields(o + "openevolve/config.py", "Config")
    diff_mismatch = (
        "diff_based_generation" in assigned
        and "diff_based_generation" not in fields
        and "diff_based_evolution" in fields
    )
    return {
        "audit_type": "static source checks only",
        "reviewed_on": lock["reviewed_on"],
        "repositories": repositories,
        "implementation_anchors": parsed,
        "compatibility_findings": {
            "skydiscover_imports_missing_shinka_runner_module": missing_module,
            "skydiscover_imports_missing_shinka_runner_export": missing_export,
            "skydiscover_openevolve_diff_setting_name_mismatch": diff_mismatch,
        },
        "framework_runtime_tested": False,
        "llm_calls_made": 0,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
