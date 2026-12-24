from __future__ import annotations

import pytest

from app.services.parsers import included_requirements, parse_requirements_txt


def parse(text, **kw):
    return parse_requirements_txt(text, **kw)


def names(res):
    return [d.name for d in res.dependencies]


def test_basic():
    res = parse("requests>=2.0\nFlask==2.3.1\nclick\n")
    assert names(res) == ["requests", "Flask", "click"]
    d = res.dependencies
    assert d[0].constraint == ">=2.0"
    assert d[1].constraint == "==2.3.1" and d[1].normalized == "flask"
    assert d[2].constraint == ""
    assert all(x.ecosystem == "pypi" and x.dep_type == "prod" and x.source_file == "requirements.txt" for x in d)
    assert res.warnings == []


def test_custom_source_file():
    assert parse("a\n", source_file="requirements/base.txt").dependencies[0].source_file == "requirements/base.txt"


@pytest.mark.parametrize("text", ["", "\n\n", "   \n", "# only comment\n", "﻿", "\r\n"])
def test_empty_inputs(text):
    res = parse(text)
    assert res.dependencies == [] and res.warnings == []


def test_comments_blank_lines_and_inline_comments():
    res = parse("# header\n\nrequests==2.0  # pinned\n   # indented comment\nflask # web\n")
    assert names(res) == ["requests", "flask"]
    assert res.dependencies[0].constraint == "==2.0"


def test_hash_without_space_inside_url_fragment_not_comment():
    res = parse("-e git+https://github.com/u/r.git#egg=myproj\n")
    assert res.dependencies[0].name == "myproj"


def test_bom_and_crlf():
    res = parse("﻿requests==2.0\r\nflask>=1\r\n")
    assert names(res) == ["requests", "flask"]


def test_old_mac_cr_only_lines():
    assert names(parse("a==1\rb==2\r")) == ["a", "b"]


def test_line_continuation():
    res = parse("requests>=2.0,\\\n    <3.0\nflask\n")
    assert names(res) == ["requests", "flask"]
    assert set(res.dependencies[0].constraint.split(",")) == {">=2.0", "<3.0"}


def test_line_continuation_crlf():
    res = parse("requests \\\r\n  >=2.0\r\nflask\r\n")
    assert res.dependencies[0].constraint == ">=2.0"


def test_trailing_backslash_at_eof():
    assert names(parse("requests==1.0 \\")) == ["requests"]


def test_hash_options_stripped():
    res = parse("requests==2.31.0 \\\n    --hash=sha256:aaaa \\\n    --hash=sha256:bbbb\nflask==2.0 --hash=sha256:cccc\n")
    assert names(res) == ["requests", "flask"]
    assert res.dependencies[0].constraint == "==2.31.0"
    assert res.dependencies[1].constraint == "==2.0"
    assert res.warnings == []


@pytest.mark.parametrize(
    "line",
    [
        "--index-url https://pypi.org/simple",
        "-i https://pypi.org/simple",
        "--extra-index-url https://example.com/simple",
        "--find-links ./wheels",
        "-f ./wheels",
        "--pre",
        "--trusted-host example.com",
        "--no-binary :all:",
        "--only-binary :all:",
        "--prefer-binary",
        "--require-hashes",
    ],
)
def test_option_lines_ignored_silently(line):
    res = parse(f"{line}\nrequests\n")
    assert names(res) == ["requests"]
    assert res.warnings == []


@pytest.mark.parametrize(
    "line,target",
    [
        ("-r base.txt", "base.txt"),
        ("--requirement base.txt", "base.txt"),
        ("--requirement=base.txt", "base.txt"),
        ("-c constraints.txt", "constraints.txt"),
        ("--constraint constraints.txt", "constraints.txt"),
        ("-rbase.txt", "base.txt"),
    ],
)
def test_nested_files_warn(line, target):
    res = parse(f"{line}\nrequests\n")
    assert names(res) == ["requests"]
    assert res.warnings == [f"nested requirement file not followed: {target}"]


def including(files, **more):
    def include(target):
        return parse_requirements_txt(files[target], target, include) if target in files else None
    return include


def test_nested_files_are_followed_when_they_are_there():
    files = {"base.txt": "flask>=2\n-r deeper.txt\n???\n", "deeper.txt": "click==8.1\nflask==1\n"}
    res = parse_requirements_txt("-r base.txt\nrequests\nflask\n-r nowhere.txt\n", "requirements.txt", including(files))
    assert [(d.name, d.constraint, d.source_file) for d in res.dependencies] == [
        ("flask", ">=2", "requirements.txt"), ("click", "==8.1", "requirements.txt"), ("requests", "", "requirements.txt")]
    assert "nested requirement file not followed: nowhere.txt" in res.warnings and any(w.startswith("base.txt: line 3") for w in res.warnings)


def test_constraints_limit_versions_but_name_no_dependencies():
    files = {"constraints.txt": "flask==2.3.1\nurllib3<2\nidna\n"}
    res = parse_requirements_txt("-c constraints.txt\nflask>=2\nrequests\n", "requirements.txt", including(files))
    assert [(d.name, d.constraint) for d in res.dependencies] == [("flask", ">=2,==2.3.1"), ("requests", "")] and not res.warnings


def test_included_requirements_lists_what_a_file_refers_to():
    text = "-r base.txt # shared\n--constraint=c.txt\n-e .\n--index-url https://x\nflask\n#-r off.txt\n-r\n"
    assert included_requirements(text) == ["base.txt", "c.txt"]


def test_editable_with_egg():
    res = parse("-e git+https://github.com/u/repo.git#egg=My_Proj\n--editable git+https://x/y.git#egg=other&subdirectory=z\n")
    assert [(d.name, d.skipped_reason) for d in res.dependencies] == [("My_Proj", "editable"), ("other", "editable")]
    assert res.dependencies[0].normalized == "my-proj"
    assert res.dependencies[0].constraint == ""


@pytest.mark.parametrize("line", ["-e .", "-e ./local/path", "-e git+https://github.com/u/r.git", "--editable ../x"])
def test_editable_without_egg_warns(line):
    res = parse(line + "\n")
    assert res.dependencies == []
    assert len(res.warnings) == 1


def test_markers():
    res = parse('pywin32>=300; sys_platform == "win32"\nenum34; python_version < "3.4"\nplain\n')
    d = res.dependencies
    assert d[0].marker == 'sys_platform == "win32"'
    assert d[0].constraint == ">=300"
    assert d[1].marker == 'python_version < "3.4"'
    assert d[2].marker is None


def test_marker_single_quotes_normalised():
    assert parse("a; python_version<'3.8'\n").dependencies[0].marker == 'python_version < "3.8"'


def test_extras_ignored_for_identity():
    res = parse("requests[security,socks]>=2.0\n")
    d = res.dependencies[0]
    assert d.name == "requests" and d.normalized == "requests" and d.constraint == ">=2.0"


def test_name_at_url_skipped_url():
    res = parse("mypkg @ https://example.com/mypkg-1.0.tar.gz\nother @ git+https://github.com/u/r.git@main\n")
    assert [(d.name, d.skipped_reason, d.constraint) for d in res.dependencies] == [("mypkg", "url", ""), ("other", "url", "")]


@pytest.mark.parametrize(
    "line",
    [
        "https://example.com/pkg-1.0.tar.gz",
        "http://example.com/pkg.whl",
        "./local_dir",
        "../other",
        "/abs/path/pkg.whl",
        "pkg-1.0-py3-none-any.whl",
        "dist/pkg-1.0.tar.gz",
        ".",
    ],
)
def test_bare_urls_paths_wheels_warn(line):
    res = parse(f"{line}\n")
    assert res.dependencies == []
    assert len(res.warnings) == 1


@pytest.mark.parametrize("line", ["foo bar baz", "==1.0", ">=1", "requests>=", "req uests>=1", "!!!", "foo>=1.0.0.0.0.0,,", "name[unclosed>=1"])
def test_unparseable_warns_with_line_number(line):
    res = parse(f"good==1\n\n{line}\n")
    assert names(res) == ["good"]
    assert len(res.warnings) == 1
    assert "line 3" in res.warnings[0]


def test_line_number_counts_physical_lines_for_continuations():
    res = parse("a \\\n  ==1\n!!!\n")
    assert "line 3" in res.warnings[0]


def test_duplicates_keep_first_and_warn():
    res = parse("Requests>=2\nrequests==2.31\nre_quests\nreq-uests\nREQUESTS\n")
    assert res.dependencies[0].constraint == ">=2"
    assert names(res) == ["Requests", "re_quests", "req-uests"]
    assert len([w for w in res.warnings if "requests" in w.lower()]) == 2


def test_duplicate_normalization_pep503():
    res = parse("Foo.Bar==1\nfoo_bar==2\nfoo-bar==3\n")
    assert len(res.dependencies) == 1
    assert res.dependencies[0].constraint == "==1"
    assert len(res.warnings) == 2


def test_multiple_specifiers():
    res = parse("django>=3.2, <5.0, !=4.0\n")
    assert set(res.dependencies[0].constraint.split(",")) == {">=3.2", "<5.0", "!=4.0"}


def test_wildcards_and_compatible():
    res = parse("a==1.2.*\nb~=1.4\n")
    assert [d.constraint for d in res.dependencies] == ["==1.2.*", "~=1.4"]


def test_unicode_comment_and_content():
    res = parse("# commentaire — é\nrequests  # π\n")
    assert names(res) == ["requests"]


def test_huge_file():
    text = "\n".join(f"pkg{i}==1.{i}" for i in range(5000))
    assert len(parse(text).dependencies) == 5000


def test_whitespace_around_lines():
    assert names(parse("   requests==1\t\n\tflask  \n")) == ["requests", "flask"]


def test_no_trailing_newline():
    assert names(parse("a==1\nb==2")) == ["a", "b"]
