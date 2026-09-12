import unittest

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
        self.assertIn("hello", safe_shell_cmd.invoke("echo hello"))

    def test_safe_shell_rejects_mutating_or_unrestricted_commands(self):
        for command in (
            "python -c print(2+2)",
            "python -m pip install package",
            "git status",
            "dir ../README.md",
        ):
            self.assertIn("Command is not approved", safe_shell_cmd.invoke(command))


if __name__ == "__main__":
    unittest.main()