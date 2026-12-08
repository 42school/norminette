import json
import subprocess
import sys

import pytest

from norminette.context import Context
from norminette.exceptions import CParsingError
from norminette.file import File
from norminette.i18n import set_locale
from norminette.lexer import Lexer
from norminette.registry import Registry

HEADER = """\
/* ************************************************************************** */
/*                                                                            */
/*                                                        :::      ::::::::   */
/*   {name:<51}:+:      :+:    :+:   */
/*                                                    +:+ +:+         +:+     */
/*   By: norm <norm@42.fr>                          +#+  +:+       +#+        */
/*                                                +#+#+#+#+#+   +#+           */
/*   Created: 2025/01/01 00:00:00 by norm              #+#    #+#             */
/*   Updated: 2025/01/01 00:00:00 by norm             ###   ########.fr       */
/*                                                                            */
/* ************************************************************************** */

"""


def check(source, *, filename="test.c", added_value=None):
    file = File(filename, source)
    Registry().run(Context(file, list(Lexer(file)), added_value=added_value))
    return file


def names(file):
    return [error.name for error in file.errors]


def test_set_locale_is_quiet(capsys):
    set_locale("en_US")
    assert capsys.readouterr().out == ""


def test_unmatched_lexemes_do_not_recurse():
    file = File("test.c", "int\tmain(void)\n{\n\t" + "@" * 5000 + "\n}\n")
    list(Lexer(file))
    assert names(file) == ["BAD_LEXEME"] * 5000


def test_source_accepts_non_utf8_bytes(tmp_path):
    path = tmp_path / "latin1.c"
    path.write_bytes(b"int\tmain(void)\n{\n\t// caf\xe9\n\treturn (0);\n}\n")
    assert "int" in File(str(path)).source


def test_peek_token_rejects_negative_index():
    file = File("test.c", "int\tmain(void);\n")
    context = Context(file, list(Lexer(file)))
    assert context.peek_token(-1) is None
    assert context.peek_token(-5000) is None


def test_truncated_prototype_reports_a_parsing_error():
    with pytest.raises(CParsingError):
        check("int a(int b)", filename="test.h")


def test_a_binary_file_is_reported_not_raised(tmp_path):
    path = tmp_path / "binary.c"
    path.write_bytes(bytes(range(256)) * 16)
    result = norminette(str(path))
    assert "PARSING_ERROR" in result.stdout
    assert "Traceback" not in result.stderr
    assert result.returncode == 1


def test_an_unterminated_char_is_reported_not_raised(tmp_path):
    path = tmp_path / "quote.c"
    path.write_text("int\tmain(void)\n{\n\tchar c = '" + "a" * 300 + "\n}\n")
    result = norminette(str(path))
    assert "PARSING_ERROR" in result.stdout
    assert result.returncode == 1


def test_json_survives_a_file_that_cannot_be_parsed(tmp_path):
    path = tmp_path / "binary.c"
    path.write_bytes(bytes(range(256)) * 16)
    result = norminette("--format", "json", str(path))
    assert json.loads(result.stdout)["files"][0]["status"] == "Error"


def test_a_const_argument_does_not_excuse_the_declaration(tmp_path):
    source = (
        "int\tmain(void)\n{\n\tvoid\t(*f)(const char *) = 0;\n\n\treturn (f != 0);\n}\n"
    )
    assert "DECL_ASSIGN_LINE" in names(check(source))

    excused = (
        "int\tmain(void)\n{\n\tvoid\t(*const f)(int) = 0;\n\n\treturn (f != 0);\n}\n"
    )
    assert "DECL_ASSIGN_LINE" not in names(check(excused))


def test_an_unsupported_extension_does_not_hide_the_others(tmp_path):
    (tmp_path / "Makefile").write_text("all:\n")
    good = write(tmp_path, "good.c", "int\tmain(void)\n{\n\treturn (0);\n}\n")

    result = norminette(str(tmp_path / "Makefile"), good)
    assert "is not valid C or C header file" in result.stdout
    assert "good.c: OK!" in result.stdout
    assert result.returncode == 1


def test_an_address_argument_is_still_a_call():
    source = (
        "void\tf(char *d, char *s1, char *s2)\n{\n"
        "\tft_strlcpy(&d[ft_strlen(s1)], s2, 1);\n}\n"
    )
    assert "VAR_DECL_START_FUNC" not in names(check(source))

    declaration = "void\tf(void)\n{\n\tt_example\t(*fp)(void);\n\n\tfp = 0;\n}\n"
    assert "TAB_INSTEAD_SPC" not in names(check(declaration))


def test_a_constant_expression_is_not_a_pointer():
    source = "int\tmain(void)\n{\n\tdouble\tx;\n\n\tx = (double)(90 / 640) * 6;\n\treturn ((int)x);\n}\n"
    assert "SPC_AFTER_POINTER" not in names(check(source))

    pointer = "int\tmain(int *p)\n{\n\tint\tx;\n\n\tx = (int) * p;\n\treturn (x);\n}\n"
    assert "SPC_AFTER_POINTER" in names(check(pointer))


def test_a_line_holding_only_a_space_at_eof_is_not_a_crash():
    file = check("void\tfn(int a)\n ")
    assert "INVALID_HEADER" in names(file)


def test_ternary_is_allowed_in_a_define_only():
    define = check("# define FOO (1 ? 2 : 3)\n", added_value=["CheckDefine"])
    assert "TERNARY_FBIDDEN" not in names(define)

    source = "int\tmain(void)\n{\n\tint\tdefine;\n\n\tdefine = 1;\n\treturn (define ? 2 : 3);\n}\n"
    variable = check(source, added_value=["CheckDefine"])
    assert "TERNARY_FBIDDEN" in names(variable)


def test_long_comment_does_not_move_the_comment_token():
    source = "int\tmain(void)\n{\n\t/*\n\t** " + "A" * 90 + "\n\t*/\n\treturn (0);\n}\n"
    file = check(source)
    scopes = [it for it in file.errors if it.name == "WRONG_SCOPE_COMMENT"]
    assert [(it.highlights[0].lineno, it.highlights[0].column) for it in scopes] == [
        (3, 5)
    ]


def norminette(*args):
    return subprocess.run(
        [sys.executable, "-m", "norminette", *args],
        capture_output=True,
        text=True,
    )


def write(directory, name, body):
    path = directory / name
    path.write_text(HEADER.format(name=name) + body)
    return str(path)


def test_a_file_holding_only_notices_exits_zero(tmp_path):
    path = write(tmp_path, "notice.c", 'char\t*g_a = "\\q";\n')
    result = norminette(path)
    assert "notice.c: OK!" in result.stdout
    assert "Notice: UNKNOWN_ESCAPE" in result.stdout
    assert result.returncode == 0


def test_a_broken_file_does_not_hide_the_others(tmp_path):
    first = write(tmp_path, "first.c", "int\tmain(void)\n{\n\treturn (0)\n}\n")
    broken = write(tmp_path, "broken.c", "int\tmain(void)\n{\n\t)(}{;\n}\n")
    last = write(tmp_path, "last.c", "int\tmain(void)\n{\n\treturn (0);\n}\n")

    result = norminette(first, broken, last)
    assert "first.c:" in result.stdout
    assert "broken.c:" in result.stdout
    assert "last.c: OK!" in result.stdout
    assert result.returncode == 1


def test_json_output_holds_nothing_but_json(tmp_path):
    path = write(tmp_path, "broken.c", "int\tmain(void)\n{\n\t)(}{;\n}\n")
    result = norminette("--format", "json", path)
    assert json.loads(result.stdout)["files"][0]["status"] == "Error"


def test_an_unsupported_extension_is_a_failure(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello\n")
    assert norminette(str(path)).returncode == 1


def in_function(*lines):
    body = "".join(f"\t{line}\n" if line else "\n" for line in lines)
    return f"int\tmain(void)\n{{\n{body}\treturn (0);\n}}\n"


@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param(["int\tvalues[5] = {10, 20, 30, 40, 50};"], id="fixed"),
        pytest.param(["int\tvalues[] = {10, 20, 30, 40, 50};"], id="inferred"),
        pytest.param(["int\tvalues[5] = {1, 2};"], id="partial"),
        pytest.param(["int\tvalues[5] = {0};"], id="zeroed"),
        pytest.param(["int\tmatrix[2][3] = {{1, 2, 3}, {4, 5, 6}};"], id="matrix"),
        pytest.param(["char\tname[] = {'C', 'e', 'n', '\\0'};"], id="char"),
        pytest.param(["int\t*ptrs[2] = {&a, &b};"], id="array-of-pointers"),
        pytest.param(
            ["void\t(*fns[2])(void) = {a, b};"], id="array-of-function-pointers"
        ),
        pytest.param(
            ["int\t(*fns[2][2])(int) = {{a, b}, {c, d}};"],
            id="matrix-of-function-pointers",
        ),
        pytest.param(["t_point\tpoints[2] = {{1, 2}, {3, 4}};"], id="typedef-array"),
        pytest.param(["struct s\tlist[2] = {{1}, {2}};"], id="struct-array"),
        pytest.param(
            ["int\tmatrix[2][3] = {", "\t\t{1, 2, 3},", "\t\t{4, 5, 6}", "\t};"],
            id="multiline",
        ),
        pytest.param(
            ["int\tvalues[3] =", "\t{1, 2, 3};"],
            id="brace-on-next-line",
        ),
    ],
)
def test_an_array_may_be_initialized_at_declaration(declaration):
    source = in_function(*declaration, "")
    assert "DECL_ASSIGN_LINE" not in names(check(source))


@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param("int\tvalue = 42;", id="scalar"),
        pytest.param("int\t*ptr = NULL;", id="pointer"),
        pytest.param("struct s\tpoint = {1, 2};", id="struct"),
        pytest.param('char\tname[] = "Censera";', id="string-literal"),
        pytest.param("int\tvalue = other[0];", id="scalar-from-element"),
        pytest.param("int\t(*ptr)[3] = {0};", id="pointer-to-array"),
        pytest.param("int\t*(*ptr)[3] = {0};", id="pointer-to-array-of-pointers"),
        pytest.param(
            "void\t(*fp)(int x[2]) = {0};", id="function-pointer-with-array-param"
        ),
    ],
)
def test_other_declarations_still_cannot_be_initialized(declaration):
    source = in_function(declaration, "")
    assert "DECL_ASSIGN_LINE" in names(check(source))


def test_an_array_initializer_does_not_excuse_its_neighbours():
    source = in_function(
        "int\tlist[3] = {1, 2, 3};",
        "int\tvalue = 4;",
        "int\tother;",
        "",
        "other = 5;",
        "value = other;",
    )
    errors = [
        error for error in check(source).errors if error.name == "DECL_ASSIGN_LINE"
    ]
    assert len(errors) == 1
    assert errors[0].highlights[0].lineno == 4



@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param("int\ta[2] = {1, 2}, b = 3;", id="scalar-assignment"),
        pytest.param("int\ta[2] = {1, 2}, b = {3};", id="scalar-brace-initializer"),
    ],
)
def test_array_initialization_exception_does_not_leak_to_other_declarators(
    declaration,
):
    errors = names(check(in_function(declaration, "")))
    assert "DECL_ASSIGN_LINE" in errors
    assert "MULT_DECL_LINE" not in errors


