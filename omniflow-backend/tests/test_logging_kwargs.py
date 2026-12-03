"""structlog reserves the keyword `event` (it is the log message): `log.info("msg", event=x)` raises
TypeError: meth() got multiple values for argument 'event' — in production it fired AFTER the customer's reply had been published.
This lint walks every Python file of the project and fails if any logger call passes `event=` (also through `.bind(...)`)."""
import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "critical", "exception", "msg", "log", "bind", "new"}


def offenders(source: str, filename: str = "<src>") -> list[tuple[str, int, str]]:
    out = []
    for node in ast.walk(ast.parse(source, filename)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOG_METHODS:
            receiver = ast.unparse(node.func.value).lower()
            if "log" in receiver and any(k.arg == "event" for k in node.keywords):
                out.append((filename, node.lineno, ast.unparse(node.func)))
            if "log" in receiver and any(k.arg is None and isinstance(k.value, ast.Dict) and any(isinstance(x, ast.Constant) and x.value == "event" for x in k.value.keys) for k in node.keywords):
                out.append((filename, node.lineno, ast.unparse(node.func)))
    return out


class NoEventKwargInLogCalls(unittest.TestCase):
    def test_the_linter_catches_the_bug(self):
        self.assertTrue(offenders('log.info("sent", event=sres.event)'))
        self.assertTrue(offenders('logger.warning("x", event=1, error="e")'))
        self.assertTrue(offenders('log = logger.bind(event="x")'))
        self.assertTrue(offenders('log.info("x", **{"event": 1})'))
        self.assertFalse(offenders('log.info("x", sales_event=1, event_id=2)'))
        self.assertFalse(offenders('publisher.send(event=x)'))                       # not a logger

    def test_no_logger_call_in_the_project_uses_event_as_a_keyword(self):
        bad = []
        for folder in ("src", "scripts"):
            for path in (ROOT / folder).rglob("*.py"):
                try:
                    bad += offenders(path.read_text(encoding="utf-8"), str(path.relative_to(ROOT)))
                except SyntaxError:
                    continue
        self.assertEqual(bad, [], "structlog reserves `event`: use another keyword name (e.g. sales_event=)")


if __name__ == "__main__":
    unittest.main()
