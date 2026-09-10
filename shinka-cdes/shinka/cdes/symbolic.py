"""An explicit, small AST grammar for the sine demonstration.

This is symbolic syntax/scope checking, not an SMT proof of sine accuracy.
The trusted grammar is supplied by the task author. From violations we learn
forbidden AST productions, for example Call regardless of spelling or alias.
Only productions already forbidden by that grammar may become hard certificates.
LLM-written prose can never add a hard rule. Numeric failures remain exact-source
exclusions. This distinction prevents unjustified generalization from one test.
"""

import ast
import codeop
import math


class SineGrammar:
    VERSION = "sine-polynomial-ast-v1"
    ALLOWED = {
        ast.Module,
        ast.FunctionDef,
        ast.arguments,
        ast.arg,
        ast.Return,
        ast.Assign,
        ast.Name,
        ast.Load,
        ast.Store,
        ast.Constant,
        ast.BinOp,
        ast.UnaryOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.Pow,
        ast.USub,
        ast.UAdd,
    }

    def reject(self, reason, node=None, learned=False):
        return dict(
            decision="backtrack",
            reason=reason,
            authority="symbolic",
            line=getattr(node, "lineno", 1),
            learned_certificate=learned,
        )

    def check(self, source, done, database):
        """Check every parseable prefix and always check completed code.

        Incomplete syntax is allowed only while done is false. An incomplete
        function header is not a valid final program. No source is executed here.
        """
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            if not done:
                try:
                    if codeop.compile_command(source, symbol="exec") is None:
                        return None
                except (SyntaxError, OverflowError, ValueError):
                    pass
            return dict(
                self.reject(f"Invalid Python syntax: {exc.msg}"), line=exc.lineno or 1
            )

        # Only revalidated grammar facts are enforced across distinct programs.
        # A forged database row claiming that an allowed node is forbidden fails
        # this validation and cannot narrow the language.
        learned = set()
        for row in database.recent(1000):
            payload = row["payload"]
            if not isinstance(payload, dict):
                continue
            if (
                row["kind"] == "grammar_clause"
                and payload.get("grammar") == self.VERSION
            ):
                name = payload.get("production")
                cls = getattr(ast, str(name), None)
                if (
                    isinstance(cls, type)
                    and issubclass(cls, ast.AST)
                    and cls not in self.ALLOWED
                ):
                    learned.add(name)
            if done and row["kind"] == "evaluation_failure" and row["source"] == source:
                return self.reject("This exact source previously failed evaluation")
        for node in ast.walk(tree):
            name = type(node).__name__
            if name in learned:
                return self.reject(
                    f"Learned grammar certificate blocks {name}", node, True
                )
        for node in ast.walk(tree):
            if type(node) not in self.ALLOWED:
                name = type(node).__name__
                database.add(
                    "grammar_clause",
                    source,
                    dict(
                        grammar=self.VERSION,
                        production=name,
                        reason="Production outside trusted polynomial grammar",
                    ),
                )
                return self.reject(
                    f"Grammar forbids {name}; stored reusable certificate", node
                )

        if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
            return self.reject("Exactly one function approximate(x) is required")
        fn = tree.body[0]
        args = fn.args
        if (
            fn.name != "approximate"
            or fn.decorator_list
            or args.posonlyargs
            or args.kwonlyargs
            or args.vararg
            or args.kwarg
            or args.defaults
            or args.kw_defaults
            or len(args.args) != 1
            or args.args[0].arg != "x"
        ):
            return self.reject("Required interface is undecorated approximate(x)", fn)
        # Optional float annotations are syntax, not names available to expressions.
        for annotation in (fn.returns, args.args[0].annotation):
            if annotation is not None and not (
                isinstance(annotation, ast.Name) and annotation.id == "float"
            ):
                return self.reject("Only float annotations are allowed", annotation)

        defined = {"x"}
        returned = False
        for statement in fn.body:
            if returned:
                return self.reject("No statements after return", statement)
            if isinstance(statement, ast.Assign):
                if len(statement.targets) != 1 or not isinstance(
                    statement.targets[0], ast.Name
                ):
                    return self.reject(
                        "Only single local assignments are allowed", statement
                    )
                target = statement.targets[0].id
                if target.startswith("__"):
                    return self.reject("Reserved local name", statement)
                value = statement.value
            elif isinstance(statement, ast.Return):
                value = statement.value
                returned = True
            else:
                return self.reject(
                    "Function body must contain assignments and return", statement
                )
            if value is None:
                return self.reject("A numeric expression is required", statement)
            for node in ast.walk(value):
                if isinstance(node, ast.Name) and node.id not in defined:
                    return self.reject(f"Undefined local {node.id}", node)
                if isinstance(node, ast.Constant):
                    if (
                        type(node.value) not in (int, float)
                        or abs(node.value) > 1e100
                        or not math.isfinite(node.value)
                    ):
                        return self.reject("Finite numeric constants required", node)
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
                    if (
                        not isinstance(node.right, ast.Constant)
                        or type(node.right.value) is not int
                        or not 0 <= node.right.value <= 32
                    ):
                        return self.reject(
                            "Powers must be integer constants in [0,32]", node
                        )
            if isinstance(statement, ast.Assign):
                defined.add(target)
        if done and not returned:
            return self.reject("Completed function must return a value", fn)
        return None
