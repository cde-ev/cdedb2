"""Filter definitions for jinja templates"""

import collections
import datetime
import decimal
import enum
import logging
import re
import threading
import xml.etree.ElementTree as etree
import zoneinfo
from collections import Counter
from collections.abc import (
    Callable,
    Collection,
    Container,
    ItemsView,
    Iterable,
    Mapping,
)
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    Union,
    overload,
)

import bleach
import freezegun.api
import icu
import jinja2
import jinja2.filters
import markdown
import markdown.extensions.tables
import markdown.extensions.toc
import markupsafe
import phonenumbers

import cdedb.database.constants as const
from cdedb.common import CdEDBObject, User, compute_checkdigit, make_persona_name
from cdedb.common.sorting import xsorted
from cdedb.config import Config

if TYPE_CHECKING:
    from cdedb.models.common import CdEDataclass

_LOGGER = logging.getLogger(__name__)
_CONFIG = Config()


# Ignore the capitalization error in function name sanitize_None.
# noinspection PyPep8Naming
def sanitize_None[T](data: T | None) -> str | T:
    """Helper to let jinja convert all ``None`` into empty strings for display
    purposes; thus we needn't be careful in this regard. (This is
    coherent with our policy that NULL and the empty string on SQL level
    shall have the same meaning).
    """
    if data is None:
        return ""
    else:
        return data


@overload
def safe_filter(val: None) -> None: ...


@overload
def safe_filter(val: str) -> markupsafe.Markup: ...


def safe_filter(val: str | None) -> markupsafe.Markup | None:
    """Custom jinja filter to mark a string as safe.

    This prevents autoescaping of this entity. To be used for dynamically
    generated code we insert into the templates. It is basically equal to
    Jinja's builtin ``|safe``-Filter, but additionally takes care about None
    values.
    """
    if val is None:
        return None
    return markupsafe.Markup(val)


def date_filter(
    val: datetime.date | str | None,
    formatstr: str = "%Y-%m-%d",
    lang: str | None = None,
    verbosity: str = "medium",
    passthrough: bool = False,
) -> str | None:
    """Custom jinja filter to format ``datetime.date`` objects.

    :param formatstr: Formatting used, if no l10n happens.
    :param lang: If not None, then localize to the passed language.
    :param verbosity: Controls localized formatting. Takes one of the
      following values: short, medium, long and full.
    :param passthrough: If True return strings unmodified.
    """
    if not val or not isinstance(val, datetime.date):
        if passthrough and isinstance(val, str) and val and val != datetime.date.min:
            return val
        return None

    if val == datetime.date.min:
        return "N/A"

    if lang:
        verbosity_mapping = {
            "short": icu.DateFormat.SHORT,
            "medium": icu.DateFormat.MEDIUM,
            "long": icu.DateFormat.LONG,
            "full": icu.DateFormat.FULL,
        }
        locale = icu.Locale(lang)
        date_formatter = icu.DateFormat.createDateInstance(
            verbosity_mapping[verbosity], locale
        )
        effective = datetime.datetime.combine(val, datetime.time())
        if not hasattr(effective, '_date_to_freeze'):
            # This branch is only avoided if freezegun is in effect
            # (hence only under test).
            #
            # Sadly pyICU is incompatible with freezegun (see for example
            # https://github.com/spulec/freezegun/issues/207). Thus we have
            # to forfeit nicely formatted dates in this scenario.
            #
            # The attribute check is a bit fragile, but no better way to
            # detect freezegun was available.
            return date_formatter.format(effective)
    return val.strftime(formatstr)


def datetime_filter(
    val: datetime.datetime | str | None,
    formatstr: str = "%Y-%m-%d %H:%M (%Z)",
    lang: str | None = None,
    passthrough: bool = False,
) -> str | None:
    """Custom jinja filter to format ``datetime.datetime`` objects.

    :param formatstr: Formatting used, if no l10n happens.
    :param lang: If not None, then localize to the passed language.
    :param passthrough: If True return strings unmodified.

    >>> datetime_filter("2026-09-21 12:00:00+00:00")
    '2026-09-21 14:00 (CEST)'
    >>> datetime_filter("abc")

    >>> datetime_filter("2026-09-21 12:00:00+00:00", passthrough=True)
    '2026-09-21 12:00:00+00:00'
    """
    if not val or not isinstance(val, datetime.datetime):
        if isinstance(val, str) and val:
            if passthrough:
                return val
            try:
                val = datetime.datetime.fromisoformat(val)
            except Exception:
                return None
        else:
            return None

    if val.tzinfo is not None:
        val = val.astimezone(_CONFIG["DEFAULT_TIMEZONE"])
    else:
        _LOGGER.warning(f"Found naive datetime object {val}.")

    if lang:
        locale = icu.Locale(lang)
        datetime_formatter = icu.DateFormat.createDateTimeInstance(
            icu.DateFormat.MEDIUM, icu.DateFormat.MEDIUM, locale
        )
        zone: zoneinfo.ZoneInfo = _CONFIG["DEFAULT_TIMEZONE"].key
        datetime_formatter.setTimeZone(icu.TimeZone.createTimeZone(zone))
        # isinstance check is always true since freezegun overiddes __instancecheck__
        # if isinstance(val, freezegun.api.FakeDatetime):
        if type(val) is freezegun.api.FakeDatetime:
            # icu cannot deal with FakeDatetime objects, convert them
            val = freezegun.api.real_datetime.fromtimestamp(val.timestamp())
        return datetime_formatter.format(val)
    else:
        return val.strftime(formatstr)


def timedelta_filter(delta: datetime.timedelta, gettext: Callable[[str], str]) -> str:
    """Pretty representation of duration."""
    if delta.days:
        return gettext("{days}\xa0days, {hours}\xa0hours").format(
            days=delta.days, hours=delta.seconds // (60 * 60)
        )
    elif hours := delta.seconds // (60 * 60):
        return gettext("{hours}\xa0hours, {minutes}\xa0minutes").format(
            hours=hours, minutes=(delta.seconds % (60 * 60)) // 60
        )
    elif minutes := delta.seconds // 60:
        return gettext("{minutes}\xa0minutes, {seconds}\xa0seconds").format(
            minutes=minutes, seconds=delta.seconds % 60
        )
    elif delta.seconds >= 10:
        return gettext("{seconds}\xa0sseconds, {milliseconds}\xa0milliseconds").format(
            seconds=delta.seconds, milliseconds=delta.microseconds // 1000
        )
    else:
        return gettext("{milliseconds}\xa0milliseconds").format(
            milliseconds=delta.seconds * 1000 + delta.microseconds // 1000
        )


@overload
def money_filter(val: None, currency: str = "EUR", lang: str = "de") -> None: ...


@overload
def money_filter(
    val: decimal.Decimal | int, currency: str = "EUR", lang: str = "de"
) -> str: ...


def money_filter(
    val: decimal.Decimal | int | None, currency: str = "EUR", lang: str = "de"
) -> str | None:
    """Custom jinja filter to format ``decimal.Decimal`` objects.

    This is for values representing monetary amounts.
    """
    if val is None:
        return None

    locale = icu.Locale(lang)
    formatter = icu.NumberFormatter.withLocale(locale).unit(icu.CurrencyUnit(currency))
    return formatter.formatDecimal(str(val).encode())


@overload
def decimal_filter(val: None, lang: str) -> None: ...


@overload
def decimal_filter(val: float, lang: str) -> str: ...


def decimal_filter(val: float | None, lang: str) -> str | None:
    """Cutom jinja filter to format floating point numbers."""
    if val is None:
        return None

    locale = icu.Locale(lang)
    formatter = icu.NumberFormatter.withLocale(locale)
    return formatter.formatDouble(val)


@overload
def cdedbid_filter(val: None) -> None: ...


@overload
def cdedbid_filter(val: int) -> str: ...


# TODO make this (additionally?) a property of Persona
def cdedbid_filter(val: int | None) -> str | None:
    """Custom jinja filter to format persona ids with a check digit. Every user
    visible id should be formatted with this filter. The check digit is
    one of the letters between 'A' and 'K' to make a clear distinction
    between the numeric id and the check digit.
    """
    if val is None:
        return None
    return f"DB-{val}-{compute_checkdigit(val)}"


@overload
def iban_filter(val: None) -> None: ...


@overload
def iban_filter(val: str) -> str: ...


def iban_filter(val: str | None) -> str | None:
    """Custom jinja filter for displaying IBANs in nice to read blocks."""
    if val is None:
        return None
    else:
        val = val.strip().replace(" ", "")
        return " ".join(val[x : x + 4] for x in range(0, len(val), 4))


@overload
def hidden_iban_filter(val: None) -> None: ...


@overload
def hidden_iban_filter(val: str) -> str: ...


def hidden_iban_filter(val: str | None) -> str | None:
    """Custom jinja filter for hiding IBANs in nice to read blocks."""
    if val is None:
        return None
    else:
        val = val[:4] + "*" * (len(val) - 8) + val[-4:]
        return iban_filter(val)


@overload
def phone_filter(val: None) -> None: ...


@overload
def phone_filter(val: str) -> str: ...


def phone_filter(val: str | None) -> str | None:
    """Custom jinja filter to format phone numbers."""
    if val is None:
        return None

    try:
        # default to german if no region is provided
        phone = phonenumbers.parse(val, region="DE")
    except phonenumbers.NumberParseException:
        # default to the raw value if it can not be parsed
        return val

    return phonenumbers.format_number(
        phone, phonenumbers.PhoneNumberFormat.INTERNATIONAL
    )


def persona_name_filter(
    val: Union[CdEDBObject, User, "CdEDataclass"], *args: bool, **kwargs: bool
) -> str:
    """Wrapper to format persona names."""
    if isinstance(val, User):
        return val.persona_name(*args, **kwargs)
    else:
        # TODO this leads to cyclic imports otherwise
        from cdedb.models.core import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
            CdEDataclass,
            PersonaName,
        )

        if isinstance(val, PersonaName):
            return val.get_name(*args, **kwargs)
        elif isinstance(val, CdEDataclass):
            val = val.as_dict()
        return make_persona_name(val, *args, **kwargs)


@overload
def escape_filter(val: None) -> None: ...


@overload
def escape_filter(val: str) -> markupsafe.Markup: ...


def escape_filter(val: str | None) -> markupsafe.Markup | None:
    """Custom jinja filter to reconcile escaping with the finalize method
    (which suppresses all ``None`` values and thus mustn't be converted to
    strings first).

    .. note:: Actually this returns a jinja specific 'safe string' which
      will remain safe when operated on. This means for example that the
      linebreaks filter has to make the string unsafe again, before it can
      work.
    """
    if val is None:
        return None
    else:
        return markupsafe.escape(val)


LATEX_ESCAPE_REGEX = (
    (re.compile(r'\\'), r'\\textbackslash '),
    (re.compile(r'([{}_#%&$])'), r'\\\1'),
    (re.compile(r'~'), r'\~{}'),
    (re.compile(r'\^'), r'\^{}'),
    (re.compile(r'"'), r"''"),
)


@overload
def tex_escape_filter(val: None) -> None: ...


@overload
def tex_escape_filter(val: Any) -> str: ...


def tex_escape_filter(val: Any | None) -> str | None:
    """Custom jinja filter for escaping LaTeX-relevant charakters."""
    if val is None:
        return None
    else:
        val = str(val)
        for pattern, replacement in LATEX_ESCAPE_REGEX:
            val = pattern.sub(replacement, val)
        return val


def format_filter(val: str, *args: Any, **kwargs: Any) -> str:
    """Override jinjas default format filter."""
    val = jinja2.filters.soft_str(val)

    # Catch old-style-formatting during testing.
    try:
        val_ = val % (args or kwargs)
    except TypeError:
        pass
    else:
        if val_ != val:
            raise RuntimeError(val)

    return val.format(*args, **kwargs)


@overload
def enum_filter(val: None, enum_: type[enum.Enum]) -> None: ...


@overload
def enum_filter(val: int, enum_: type[enum.Enum]) -> str: ...


def enum_filter(val: int | None, enum_: type[enum.Enum]) -> str | None:
    """Custom jinja filter to convert enums to something printable.

    This exists mainly because of the possibility of None values.
    """
    if val is None:
        return None
    return str(enum_(val))


@overload
def genus_filter(val: None, female: str, male: str, unknown: str | None) -> None: ...


@overload
def genus_filter(
    val: int, female: str, male: str, unknown: str | None
) -> str | None: ...


def genus_filter(
    val: int | None, female: str, male: str, unknown: str | None = None
) -> str | None:
    """Custom jinja filter to select gendered form of a string."""
    if val is None:
        return None
    if unknown is None:
        unknown = female
    if val == const.Genders.female:
        return female
    elif val == const.Genders.male:
        return male
    else:
        return unknown


# noinspection PyPep8Naming
def stringIn_filter(val: Any, alist: Collection[Any]) -> bool:
    """Custom jinja filter to test if a value is in a list, but requiring
    equality only on string representation.

    This has to be an explicit filter becaus jinja does not support list
    comprehension.
    """
    return str(val) in (str(x) for x in alist)


@overload
def linebreaks_filter(val: None, replacement: str) -> None: ...


@overload
def linebreaks_filter(
    val: str | markupsafe.Markup, replacement: str
) -> markupsafe.Markup: ...


def linebreaks_filter(
    val: None | str | markupsafe.Markup, replacement: str = "<br>"
) -> markupsafe.Markup | None:
    """Custom jinja filter to convert line breaks to <br>.

    This filter escapes the input value (if required), replaces the linebreaks
    and marks the output as safe html.
    """
    if val is None:
        return None
    # escape the input. This function consumes an unescaped string or a
    # markupsafe.Markup safe html object and returns an escaped string.
    val = markupsafe.escape(val)
    return val.replace('\n', markupsafe.Markup(replacement))


#: bleach internals are not thread-safe, so we have to be a bit defensive
#: w.r.t. threads
BLEACH_CLEANER = threading.local()


def get_bleach_cleaner() -> bleach.sanitizer.Cleaner:
    """Constructs bleach cleaner appropiate to untrusted user content.

    If you adjust this, please adjust the markdown specification in
    the docs as well."""
    cleaner = getattr(BLEACH_CLEANER, 'cleaner', None)
    if cleaner:
        return cleaner
    tags = [
        'a', 'abbr', 'acronym', 'b', 'blockquote', 'code', 'em', 'i', 'li',
        'ol', 'strong', 'ul',
        # customizations
        'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'colgroup', 'col', 'tr', 'th',
        'thead', 'table', 'tbody', 'td', 'hr', 'p', 'span', 'div', 'pre', 'tt',
        'sup', 'sub', 'small', 'br', 'u', 'dl', 'dt', 'dd', 'details', 'summary',
        's',
    ]  # fmt: skip
    attributes = {
        'a': ['href', 'title'],
        'abbr': ['title'],
        'acronym': ['title'],
        # customizations
        '*': ['class', 'id'],
        'col': ['width'],
        'thead': ['valign'],
        'tbody': ['valign'],
        'table': ['border'],
        'th': ['colspan', 'rowspan'],
        'td': ['colspan', 'rowspan'],
        'details': ['open'],
    }
    cleaner = bleach.sanitizer.Cleaner(tags=tags, attributes=attributes)
    BLEACH_CLEANER.cleaner = cleaner
    return cleaner


@overload
def bleach_filter(val: None) -> None: ...


@overload
def bleach_filter(val: str) -> markupsafe.Markup: ...


def bleach_filter(val: str | None) -> markupsafe.Markup | None:
    """Custom jinja filter to convert sanitize html with bleach."""
    if val is None:
        return None
    return markupsafe.Markup(get_bleach_cleaner().clean(val))


#: The Markdown parser has internal state, so we have to be a bit defensive
#: w.r.t. threads
MARKDOWN_PARSER = threading.local()


def md_id_wrapper(val: str, sep: str) -> str:
    """
    Wrap the markdown toc slugify function to attach an ID prefix.

    :param val: String to be made URL friendly.
    :param sep: String to be used instead of Whitespace.
    """

    id_prefix = "CDEDB_MD_"

    return id_prefix + markdown.extensions.toc.slugify(val, sep)


# Taken from https://stackoverflow.com/a/79989982


class BootstrapTableProcessor(markdown.extensions.tables.TableProcessor):
    """Extend the default markdown table processor to add bootstrap classes."""

    def run(self, parent: etree.Element, blocks: list[str]) -> None:
        super().run(parent, blocks)
        for table in parent.findall("table"):
            # Add bootstrap classes to markdown tables.
            table.set("class", "table table-slim")


class BootstrapTableExtension(markdown.extensions.tables.TableExtension):
    """Extension that registers the above custom table processor."""

    def extendMarkdown(self, md: markdown.Markdown) -> None:
        if '|' not in md.ESCAPED_CHARS:
            md.ESCAPED_CHARS.append('|')
        processor = BootstrapTableProcessor(md.parser, self.getConfigs())
        md.parser.blockprocessors.register(processor, 'table', 75)


def get_markdown_parser() -> markdown.Markdown:
    """Constructs a markdown parser for general use.

    If you adjust this, please adjust the markdown specification in
    the docs as well."""
    md = getattr(MARKDOWN_PARSER, 'md', None)

    if md is None:
        extension_configs: Mapping[str, Mapping[str, Any]] = {
            "toc": {
                "baselevel": 4,
                "permalink": True,
                "slugify": md_id_wrapper,
            },
            'smarty': {
                'substitutions': {
                    'left-single-quote': '&sbquo;',
                    'right-single-quote': '&lsquo;',
                    'left-double-quote': '&bdquo;',
                    'right-double-quote': '&ldquo;',
                },
            },
            "footnotes": {
                "UNIQUE_IDS": True,
            },
        }
        md = markdown.Markdown(
            extensions=[
                "extra",
                "sane_lists",
                "smarty",
                "toc",
                "footnotes",
                BootstrapTableExtension(),
            ],
            extension_configs=extension_configs,
        )

        MARKDOWN_PARSER.md = md
    else:
        md.reset()
    return md


def markdown_parse_safe(val: str) -> markupsafe.Markup:
    md = get_markdown_parser()
    return bleach_filter(md.convert(val))


@overload
def md_filter(val: None) -> None: ...


@overload
def md_filter(val: str) -> markupsafe.Markup: ...


def md_filter(val: str | None) -> markupsafe.Markup | None:
    """Custom jinja filter to convert markdown to html."""
    if val is None:
        return None
    return markdown_parse_safe(val)


def dict_count_filter[T, S](value: Mapping[T, S]) -> Counter[S]:
    """Count the values of a dict and return a dict mapping entries to encounters."""
    return Counter(value.values())


@jinja2.pass_environment
def sort_filter[T](
    env: jinja2.Environment,
    value: Iterable[T],
    reverse: bool = False,
    attribute: Any | None = None,
) -> list[T]:
    """Sort an iterable using `xsorted`, using correct collation.

    TODO: With Jinja 2.11, make_multi_attrgetter should be used
    instead, since it allows to provide multiple sorting criteria.

    :param reverse: Sort descending instead of ascending.
    :param attribute: When sorting objects or dicts, an attribute or
        key to sort by. Can use dot notation like ``"address.city"``.
        Can be a list of attributes like ``"age,name"``.
    """
    key_func = jinja2.filters.make_attrgetter(env, attribute)
    return xsorted(value, key=key_func, reverse=reverse)


def dictsort_filter[T, S](
    value: Mapping[T, S], by: Literal["key", "value"] = "key", reverse: bool = False
) -> list[tuple[T, S]]:
    """Sort a dict and yield (key, value) pairs.

    Because python dicts are unsorted you may want to use this function to
    order them by key.
    """

    def sortfunc(x: Any) -> Any:
        if by == "key":
            return x[0]
        elif by == "value":
            return x[1], x[0]
        else:
            raise ValueError

    return xsorted(value.items(), key=sortfunc, reverse=reverse)


def set_filter[T](value: Iterable[T]) -> set[T]:
    """
    A simple filter to construct a Python set from an iterable object. Just
    like Jinja's builtin "list" filter, but for sets.
    """
    return set(value)


def xdictsort_filter[T, S](
    value: Mapping[T, S], attribute: str, reverse: bool = False
) -> list[tuple[T, S]]:
    """Allow sorting by an arbitrary attribute of the value.

    Jinja only provides sorting by key or entire value. Also Jinja does
    not allow comprehensions or lambdas, hence we have to use this.

    This obviously only works if the values allow access by key.

    :param attribute: name of the attribute
    """
    key = lambda item: item[1].get(attribute)
    return xsorted(value.items(), key=key, reverse=reverse)


def keysort_filter[T](
    value: Iterable[T], sortkey: Callable[[Any], Any], reverse: bool = False
) -> list[T]:
    """Sort a simple iterable by their value."""
    return xsorted(value, key=sortkey, reverse=reverse)


def keydictsort_filter[T, S](
    value: Mapping[T, S], sortkey: Callable[[Any], Any], reverse: bool = False
) -> list[tuple[T, S]]:
    """Sort a dicts items by their value."""
    return xsorted(value.items(), key=lambda e: sortkey(e[1]), reverse=reverse)


def map_dict_filter(
    d: dict[str, str], processing: Callable[[Any], str]
) -> ItemsView[str, str]:
    """
    Processes the values of some string using processing function

    :param processing: A function to be applied on the dict values
    :return: The dict with its values replaced with the processed values
    """
    return {k: processing(v) for k, v in d.items()}.items()


def enum_entries_filter(
    enum: Iterable[enum.IntEnum],
    processing: Callable[[Any], str] | None = None,
    raw: bool = False,
    prefix: str = "",
    exempt: Collection[enum.Enum] = frozenset(),
    intval: bool = False,
) -> list[tuple[enum.IntEnum | int, str]]:
    """
    Transform an Enum into a list of of (value, string) tuple entries. The
    string is piped trough the passed processing callback function to get the
    human readable and translated caption of the value.

    :param processing: A function to be applied on the value's string
        representation before adding it to the result tuple. Typically this is
        gettext()
    :param raw: If this is True, the enum entries are passed to processing as
        is, otherwise they are converted to str first.
    :param prefix: A prefix to prepend to the string output of every entry.
    :param exempt: Enum members not to include
    :param intval: Use int representation of enum for values
    :return: A list of tuples to be used in the input_checkboxes or
        input_select macros.
    """
    if processing is None:
        processing = lambda x: x
    if raw:
        pre = lambda x: x
    else:
        pre = lambda x: x.display_str() if hasattr(x, "display_str") else str(x)
    ret = (
        (int(entry) if intval else entry, prefix + processing(pre(entry)))
        for entry in enum
        if entry not in exempt
    )
    grouped = collections.defaultdict(list)
    for value, label in ret:
        group_label = value.optgroup_label() if hasattr(value, "optgroup_label") else ""
        if group_label:
            group_label = processing(group_label)
        label_addon = value.label_addon() if hasattr(value, "label_addon") else ""
        if label_addon:
            label_addon = processing(label_addon)
            label = f"{label} ({label_addon})"
        grouped[group_label].append((value, label))
    if len(grouped) == 1:
        return list(grouped.values())[0]
    return grouped  # type: ignore[return-value]


def multiselect_selectize_filter(
    entries: Iterable[tuple[int | enum.IntEnum, str]],
) -> list[CdEDBObject]:
    """Convert (value, title)s to format taken by the cdedbMultiSelect JS function."""
    return [{'id': e[0], 'name': e[1]} for e in entries]


def dict_entries_filter[S](
    items: list[tuple[Any, Union[Mapping[str, S], "CdEDataclass"]]], *args: str
) -> list[tuple[S, ...]]:
    """
    Transform a list of dict items with dict-type values into a list of
    tuples of specified fields of the value dict.

    Example::

        >>> items = [(1, {'id': 1, 'name': 'a', 'active': True}),
        ...          (2, {'id': 2, 'name': 'b', 'active': False})]
        >>> dict_entries_filter(items, 'name', 'active')
        [('a', True), ('b', False)]

    :param items: A list of 2-element tuples. The first element of each
      tuple is ignored, the second must be a dict
    :param args: Additional positional arguments describing which keys of
      the dicts should be inserted in the resulting tuple
    :return: A list of tuples (e.g. to be used in the input_checkboxes or
      input_select macros), built from the selected fields of the dicts
    """
    # TODO this leads to cyclic imports otherwise
    from cdedb.models.common import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
        CdEDataclass,
    )

    values = [v.to_database() if isinstance(v, CdEDataclass) else v for _, v in items]
    return [tuple(value[k] for k in args) for value in values]


def entries_filter(
    entities: Mapping[Any, "CdEDataclass"] | Iterable["CdEDataclass"],
    *args: str,
    group: str = "",
    default_group: str = "",
    include: Container[int] | None = None,
) -> list[tuple[Any, ...]] | dict[Any, list[tuple[Any, ...]]]:
    """Transform a dict of dataclasses into a list of tuples of specified fields.

    :param entities: A dict of CdEDataclasses.
    :param args: Additional positional arguments describing which keys of
      the dataclasses should be inserted in the resulting tuple
    :param include: An iteratable to search for entities' ids. Only entities with
      their id being in `include` are included in the results list
    :return: A list of tuples (e.g. to be used in the input_checkboxes or
      input_select macros), built from the selected fields of the dataclasses.
    """
    if isinstance(entities, dict):
        entities = entities.values()
    ret = collections.defaultdict(list)
    for entity in entities:
        if include is None or entity.id in include:
            ret[getattr(entity, group, None) or default_group].append(
                tuple(getattr(entity, key) for key in args)
            )
    if len(ret) == 1:
        return list(ret.values())[0]
    return ret


def hasattr_filter(entity: object, attr: Any) -> bool:
    return hasattr(entity, attr)


#: Dictionary of custom filters we make available in the templates.
JINJA_FILTERS = {
    'date': date_filter,
    'datetime': datetime_filter,
    'timedelta': timedelta_filter,
    'money': money_filter,
    'decimal': decimal_filter,
    'cdedbid': cdedbid_filter,
    'iban': iban_filter,
    'hasattr': hasattr_filter,
    'hidden_iban': hidden_iban_filter,
    'phone': phone_filter,
    'persona_name': persona_name_filter,
    'escape': escape_filter,
    'e': escape_filter,
    'stringIn': stringIn_filter,
    'genus': genus_filter,
    'linebreaks': linebreaks_filter,
    'map_dict': map_dict_filter,
    'md': md_filter,
    'dictcount': dict_count_filter,
    'enum': enum_filter,
    'sort': sort_filter,
    'keysort': keysort_filter,
    'dictsort': dictsort_filter,
    'xdictsort': xdictsort_filter,
    'keydictsort': keydictsort_filter,
    's': safe_filter,
    'set': set_filter,
    'tex_escape': tex_escape_filter,
    'te': tex_escape_filter,
    'enum_entries': enum_entries_filter,
    'multiselect_selectize': multiselect_selectize_filter,
    'dict_entries': dict_entries_filter,
    'entries': entries_filter,
    'format': format_filter,
}
