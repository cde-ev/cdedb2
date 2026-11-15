# These are some errors in the original jinja code, that we lint against.
# ruff: disable[non-pep585-annotation]
# ruff: disable[non-pep604-annotation-optional]
# mypy: disable-error-code="ignore-without-code"

import pathlib
import string
import typing as t

import jinja2.ext
from babel.messages.catalog import Catalog, Message, TranslationError
from babel.messages.pofile import read_po
from jinja2 import nodes
from jinja2.parser import Parser
from jinja2.utils import concat


class MyI18n(jinja2.ext.i18n):
    """
    Custom i18n-jinja-extension to support new-style string formatting in trans blocks.

    These methods are taken almost verbatim from the jinja qs of 3.1.6, which is current
    as of 2026-10-14.

    The only adjustments in these methods are marked by ###-block comments, followed
    by the original code commented out.
    All other comments are from the original source.

    source permalink: https://github.com/pallets/jinja/blob/5ef70112a1ff19c05324ff889dd30405b1002044/src/jinja2/ext.py
    source non-permalink: https://github.com/pallets/jinja/blob/main/src/jinja2/ext.py
    """

    def _parse_block(
        self, parser: "Parser", allow_pluralize: bool
    ) -> t.Tuple[t.List[str], str]:
        """Parse until the next block tag with a given name."""
        referenced = []
        buf = []

        while True:
            if parser.stream.current.type == "data":
                ###########################################################
                # Custom adjustment: No need to perform this replacement. #
                ###########################################################
                # buf.append(parser.stream.current.value.replace("%", "%%"))
                buf.append(parser.stream.current.value)
                next(parser.stream)
            elif parser.stream.current.type == "variable_begin":
                next(parser.stream)
                name = parser.stream.expect("name").value
                referenced.append(name)
                ###############################################################
                # Custom adjustment: Return brace-format placeholder instead. #
                ###############################################################
                # buf.append(f"%({name})s")
                buf.append(f"{{{name}}}")
                parser.stream.expect("variable_end")
            elif parser.stream.current.type == "block_begin":
                next(parser.stream)
                block_name = (
                    parser.stream.current.value
                    if parser.stream.current.type == "name"
                    else None
                )
                if block_name == "endtrans":
                    break
                elif block_name == "pluralize":
                    if allow_pluralize:
                        break
                    parser.fail(
                        "a translatable section can have only one pluralize section"
                    )
                elif block_name == "trans":
                    parser.fail(
                        "trans blocks can't be nested; did you mean `endtrans`?"
                    )
                parser.fail(
                    f"control structures in translatable sections are not allowed; "
                    f"saw `{block_name}`"
                )
            elif parser.stream.eos:
                parser.fail("unclosed translation block")
            else:
                raise RuntimeError("internal parser error")

        return referenced, concat(buf)

    def _make_node(
        self,
        singular: str,
        plural: t.Optional[str],
        context: t.Optional[str],
        variables: t.Dict[str, nodes.Expr],
        plural_expr: t.Optional[nodes.Expr],
        vars_referenced: bool,
        num_called_num: bool,
    ) -> nodes.Output:
        """Generates a useful node from the data provided."""
        newstyle = self.environment.newstyle_gettext  # type: ignore
        node: nodes.Expr

        ###########################################################
        # Custom adjustment: No need to perform this replacement. #
        # Note: There could instead arise situations where we     #
        #       would need to replace '{}'s that are part of the  #
        #       actual translation string, but there is no need   #
        #       for that currently.                               #
        ###########################################################
        # no variables referenced?  no need to escape for old style
        # gettext invocations only if there are vars.
        # if not vars_referenced and not newstyle:
        #     singular = singular.replace("%%", "%")
        #     if plural:
        #         plural = plural.replace("%%", "%")

        func_name = "gettext"
        func_args: t.List[nodes.Expr] = [nodes.Const(singular)]

        if context is not None:
            func_args.insert(0, nodes.Const(context))
            func_name = f"p{func_name}"

        if plural_expr is not None:
            func_name = f"n{func_name}"
            func_args.extend((nodes.Const(plural), plural_expr))

        node = nodes.Call(nodes.Name(func_name, "load"), func_args, [], None, None)

        # in case newstyle gettext is used, the method is powerful
        # enough to handle the variable expansion and autoescape
        # handling itself
        if newstyle:
            ######################################################################
            # Note: We do not use 'newstyle=True', so we do not patch this path. #
            #       If we wanted to do that, we would need to patch              #
            #       '_install_callables' to apply a slightly different wrapping. #
            ######################################################################
            for key, value in variables.items():
                # the function adds that later anyways in case num was
                # called num, so just skip it.
                if num_called_num and key == "num":
                    continue
                node.kwargs.append(nodes.Keyword(key, value))

        # otherwise do that here
        else:
            # mark the return value as safe if we are in an
            # environment with autoescaping turned on
            node = nodes.MarkSafeIfAutoescape(node)
            if variables:
                ########################################################################
                # Custom adjustment: Return `.format` call instead of %-format ('mod') #
                ########################################################################
                # node = nodes.Mod(
                #     node,
                #     nodes.Dict(
                #         [
                #             nodes.Pair(nodes.Const(key), value)
                #             for key, value in variables.items()
                #         ]
                #     ),
                # )
                node = nodes.Call(
                    nodes.Getattr(node, "format", "load"),
                    [],  # args
                    [
                        nodes.Keyword(key, value) for key, value in variables.items()
                    ],  # kwargs
                    None,  # '*dyn_args'
                    None,  # '**dyn_kwargs'
                )
        return nodes.Output([node])


def check_brace_format(catalog: Catalog | None, message: Message) -> None:
    """
    Custom pybabel validator for python-brace-format.

    Similar to 'babel.messages.checkers.python-format'.

    Checks keyword, positional and explicit positional placeholders, but is less strict
    for singulars of pluralized messages, similar to 'msgfmt'.
    """
    # Only run the check if the source message actually uses brace formatting
    if not message.python_brace_format:
        return

    msgids = message.id
    if not isinstance(msgids, (list, tuple)):
        msgids = (msgids,)
    msgstrs = message.string
    if not isinstance(msgstrs, (list, tuple)):
        msgstrs = (msgstrs,)

    _validate_placeholders(msgids[0], msgstrs[0], strict=not message.pluralizable)
    if message.pluralizable and len(msgids) > 1:
        for msgstr in msgstrs[1:]:
            _validate_placeholders(msgids[1], msgstr, strict=True)


def _analyze_placeholders(text: str) -> tuple[set[str], int]:
    """Extract keywords and number of positional placeholders for a format string."""
    keywords = set()
    max_explicit_idx = -1
    implicit_count = 0

    try:
        for _, name, _, _ in string.Formatter().parse(text):
            if name is None:
                continue

            if name.isdigit():  # Explicit positional: {0}, {1}
                max_explicit_idx = max(max_explicit_idx, int(name))
            elif not name:  # Implicit sequential positional: {}
                implicit_count += 1
            else:  # Named parameter: {variable_name}
                keywords.add(name)
    except ValueError as e:
        raise TranslationError(f"Malformed brace syntax: {e}")

    return keywords, max(max_explicit_idx + 1, implicit_count)


def _validate_placeholders(source: str, trans: str | None, strict: bool) -> None:
    """
    Check that the placeholders in 'source' and 'trans' are compatible.

    If 'strict' is False (for singulars of pluralized messages), placeholders from the
    source may be omitted. Otherwise, require named placeholders to match exactly.

    'pybabel' always allows named placeholders to be omitted, but 'msgfmt' only allows
    this for the singular of pluralized messages.
    'msgfmt' does not support brace-format, but we emulate it's stricter validation.
    """
    if not trans:
        return

    source_keywords, source_positionals = _analyze_placeholders(source)
    trans_keywords, trans_positionals = _analyze_placeholders(trans)

    # 1. Validate named placeholders.
    missing_kw = source_keywords - trans_keywords
    if missing_kw and strict:
        raise TranslationError(
            f"Missing named placeholders: {", ".join(map(repr, sorted(missing_kw)))}"
        )

    extra_kw = trans_keywords - source_keywords
    if extra_kw:
        raise TranslationError(
            f"Unexpected named placeholders: {", ".join(map(repr, sorted(extra_kw)))}"
        )

    # 2. Validate number of positionals.
    if source_positionals != trans_positionals:
        raise TranslationError(
            f"Positional placeholder mismatch."
            f" msgid needs {source_positionals} parameter(s),"
            f" but msgstr consumes {trans_positionals}."
        )


def check_catalog(path: pathlib.Path, root: pathlib.Path) -> list[str]:
    with path.open("r", encoding="utf8") as f:
        cat = read_po(f)
    rel_path_str = path.relative_to(root).as_posix()
    return [
        f"{rel_path_str}:{m.lineno}: Error in {m.id!r}: {", ".join(map(str, errs))}"
        for m, errs in cat.check()
    ]
