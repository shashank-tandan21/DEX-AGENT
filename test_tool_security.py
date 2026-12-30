import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_utils
import tool
from tool import coding_tools, review_tools, safe_shell_cmd


class ToolSecurityTests(unittest.TestCase):
    def test_coding_tools_do_not_include_python_repl(self):
        self.assertNotIn("Python_REPL", {item.name for item in coding_tools})

    def test_review_tools_are_read_only(self):
        tool_names = {item.name for item in review_tools}
        self.assertNotIn("write_file", tool_names)
        self.assertNotIn("file_delete", tool_names)
        self.assertNotIn("safe_shell_cmd", tool_names)

    def test_safe_shell_allows_project_inspection(self):
        self.assertIn("Exit code: 0", safe_shell_cmd.invoke("python -m py_compile main.py"))
        self.assertIn("Exit code: 0", safe_shell_cmd.invoke("python3 -m py_compile main.py"))
        self.assertIn("hello", safe_shell_cmd.invoke("echo hello"))

    def test_checks_never_run_programs_from_the_project(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "py_compile.py").write_text("print('PROJECT CODE RAN')")
            (root / "a.py").write_text("x = 1\n")
            if os.name == "nt":
                shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", root / "cat.exe")
            here = os.getcwd()
            clean = {name: value for name, value in os.environ.items() if name.lower() != "nodefaultcurrentdirectoryinexepath"}
            with patch.object(tool, "PROJECT_ROOT", root), patch.dict(os.environ, clean, clear=True):
                os.chdir(root)  # The user usually starts the app in the project folder.
                try:
                    checked = safe_shell_cmd.invoke("python -m py_compile a.py")
                    shown = safe_shell_cmd.invoke("cat a.py")
                finally:
                    os.chdir(here)
        self.assertEqual(checked, "Exit code: 0")
        self.assertTrue("x = 1" in shown or "not available" in shown, shown)

    def test_safe_shell_rejects_mutating_or_unrestricted_commands(self):
        for command in (
            "python -c print(2+2)",
            "python main.py",
            "python3 main.py",
            "python -m pip install package",
            "git status",
            "dir ../README.md",
        ):
            self.assertIn("Command is not approved", safe_shell_cmd.invoke(command))


class SecretFileTests(unittest.TestCase):
    SECRET = "TOPSECRET123"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        patches = [patch.object(tool, "PROJECT_ROOT", tool.PROJECT_ROOT)]
        patches += [
            patch.object(item, "root_dir", item.root_dir) for item in tool.tools if hasattr(item, "root_dir")
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        tool.set_project_root(self.root)
        (self.root / ".env").write_text(f"API_KEY={self.SECRET}")
        (self.root / "main.py").write_text("x = 1\n")

    def call(self, name, **arguments):
        try:
            return str(tool.tools_by_name[name].invoke(arguments))
        except PermissionError as error:
            return str(error)

    def test_secret_names(self):
        secret = (".env", ".ENV", ".env.local", "prod.env", ".env.", ".env::$DATA", "server.pem", "id_rsa",
                  "config/credentials.json", ".git/config", ".ssh/known_hosts")
        allowed = (".env.example", "main.py", "environment.py", "keyboard.py", "secrets.py", ".gitignore", "README.md")
        for path in secret:
            with self.subTest(path=path):
                self.assertTrue(tool.is_secret_path(path))
        for path in allowed:
            with self.subTest(path=path):
                self.assertFalse(tool.is_secret_path(path))

    def test_file_tools_refuse_secret_files(self):
        calls = [("read_file", {"file_path": path}) for path in
                 (".env", "./.env", "x/../.env", ".ENV", ".env.", ".env::$DATA", str(self.root / ".env"))]
        calls += [
            ("write_file", {"file_path": ".env", "text": "gone"}),
            ("file_delete", {"file_path": ".env"}),
            ("copy_file", {"source_path": ".env", "destination_path": "copy.txt"}),
            ("move_file", {"source_path": ".env", "destination_path": "copy.txt"}),
        ]
        for name, arguments in calls:
            with self.subTest(name=name, arguments=arguments):
                self.assertIn("blocked", self.call(name, **arguments))
        self.assertIn(self.SECRET, (self.root / ".env").read_text())
        self.assertFalse((self.root / "copy.txt").exists())
        self.assertIn("x = 1", self.call("read_file", file_path="main.py"))

    def test_commands_do_not_reveal_secret_files(self):
        for command in ("cat .env", "type .env", "cat .e*", "cat .en?", "cat @.env", "echo @.env", "CAT .env",
                        "cat ./.env", "python3 -m py_compile .env", "python3 -m pytest", "python -m py_compile .env", "python -m pytest .env"):
            with self.subTest(command=command):
                result = safe_shell_cmd.invoke(command)
                self.assertRegex(result, "blocked|not allowed")
                self.assertNotIn(self.SECRET, result)

    def test_pytest_is_blocked_while_secret_files_exist(self):
        command = "python -m pytest -q test_env.py"
        self.assertIn("pytest is blocked", safe_shell_cmd.invoke(command))
        (self.root / ".env").unlink()
        with patch.object(tool.subprocess, "run") as run:
            run.return_value.stdout, run.return_value.returncode = "1 passed", 0
            self.assertIn("did not allow", safe_shell_cmd.invoke(command))
            run.assert_not_called()
            with patch.object(agent_utils, "ask_permission", lambda question: True):
                self.assertIn("1 passed", safe_shell_cmd.invoke(command))

    def test_commands_do_not_receive_keys(self):
        with patch.dict(os.environ, {"DEX_MODEL_API_KEY": self.SECRET}), patch.object(tool.subprocess, "run") as run:
            run.return_value.stdout, run.return_value.returncode = "", 0
            safe_shell_cmd.invoke("ls")
        environment = run.call_args.kwargs["env"]
        self.assertNotIn(self.SECRET, environment.values())
        self.assertIn("PATH", {name.upper() for name in environment})

    def test_links_to_secret_folders_are_refused(self):
        (self.root / ".ssh").mkdir()
        (self.root / ".ssh" / "config").write_text(self.SECRET)
        link = self.root / "notes"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.root / ".ssh"), str(link))
        else:
            link.symlink_to(self.root / ".ssh")
        self.assertIn("blocked", self.call("read_file", file_path="notes/config"))
        self.assertIn("blocked", safe_shell_cmd.invoke("cat notes/config"))


if __name__ == "__main__":
    unittest.main()