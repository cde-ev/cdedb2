# These are some errors in the original jinja code, that we lint against.
# ruff: disable[non-pep585-annotation]
# ruff: disable[non-pep604-annotation-optional]
# mypy: disable-error-code="ignore-without-code"

import typing as t

import jinja2.ext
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
