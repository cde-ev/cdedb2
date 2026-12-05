"""Dataclass definitions for core realm."""

import abc
import base64
import copy
import dataclasses
import datetime
import decimal
import email
import email.headerregistry
import email.policy
import logging
import pathlib
import re
from enum import auto
from secrets import token_urlsafe
from typing import Any, ClassVar, NotRequired, Self, TypedDict, cast

import mailmanclient.restobjects.held_message

import cdedb.common.validation.types as vtypes
import cdedb.database.constants as const
from cdedb.common import CdEDBObject, RequestState, asciificator, now
from cdedb.common.crypt import generate_encrytion_key, get_decrypt, get_encrypt
from cdedb.common.exceptions import CryptographyError
from cdedb.common.i18n import format_country_code
from cdedb.common.n_ import n_
from cdedb.common.parse.util import Accounts
from cdedb.common.roles import Realms, RealmSet, Roles, RoleSet, extract_roles
from cdedb.common.sorting import Sortkey, collate
from cdedb.config import Config
from cdedb.filter import cdedbid_filter
from cdedb.models.common import AbstractFlag, CdEDataclass, MetaFlag as Meta

_LOGGER = logging.getLogger(__name__)
CONFIG = Config()


@dataclasses.dataclass
class MetaInfo(CdEDataclass):
    database_table = "core.meta_info"

    id: vtypes.ID = dataclasses.field(
        init=False,
        default=vtypes.ID(1),
        metadata=Meta.exclude.as_dict,
    )

    # in the UI, this is named "Vereinsarchiv" instead of Finanzvorstand,
    # but we were too lazy to migrate those internal keys
    Finanzvorstand_Name: str | None = None
    Finanzvorstand_Vorname: str | None = None
    Finanzvorstand_Ort: str | None = None
    Finanzvorstand_Adresse_Einzeiler: str | None = None
    Finanzvorstand_Adresse_Zeile2: str | None = None
    Finanzvorstand_Adresse_Zeile3: str | None = None
    Finanzvorstand_Adresse_Zeile4: str | None = None
    Vorstand: str | None = None

    membership_fee_account: Accounts = Accounts.Sozialbank
    lastschrift_account: Accounts = Accounts.Sozialbank

    banner_before_login: str | None = None
    banner_after_login: str | None = None
    banner_genesis: str | None = None
    cde_misc: str | None = None

    lockdown_web: bool = False

    def get_sortkey(self) -> Sortkey:
        return ()


@dataclasses.dataclass
class EmailAddressReport(CdEDataclass):
    address: vtypes.Email
    status: const.EmailStatus
    notes: str | None = None
    # This persona has this address as username.
    user_id: vtypes.ID | None = None
    # This persona has this address as explicit mail address for at least one ml.
    subscriber_id: vtypes.ID | None = None
    # The mailinglists where this address is used as explicit address.
    ml_ids: set[vtypes.ID] = dataclasses.field(default_factory=set)

    database_table = "core.email_states"

    @classmethod
    def from_database(cls, data: CdEDBObject) -> "EmailAddressReport":
        if "ml_ids" in data:
            data["ml_ids"] = set(data["ml_ids"])
        return super().from_database(data)

    @property
    def persona_ids(self) -> set[vtypes.ID]:
        """All persona ids associated with this defect address."""
        ret = set()
        if self.user_id:
            ret.add(self.user_id)
        if self.subscriber_id:
            ret.add(self.subscriber_id)
        return ret

    def get_sortkey(self) -> Sortkey:
        return (self.status, self.address)


@dataclasses.dataclass
class AnonymousMessageData(CdEDataclass):
    database_table = "core.anonymous_messages"
    entity_key = "message_id"

    message_id: vtypes.Base64
    recipient: vtypes.Email = dataclasses.field(
        metadata=Meta.input_update_exclude.as_dict
    )
    ctime: datetime.datetime = dataclasses.field(
        metadata=Meta.input_update_exclude.as_dict
    )

    encrypted_data: str
    persona_id: vtypes.ID | None = dataclasses.field(
        init=False, default=None, metadata=Meta.exclude.as_dict
    )
    username: vtypes.Email | None = dataclasses.field(
        init=False, default=None, metadata=Meta.exclude.as_dict
    )
    subject: str | None = dataclasses.field(
        init=False, default=None, metadata=Meta.exclude.as_dict
    )

    @staticmethod
    def format_data(persona_id: vtypes.ID, username: vtypes.Email, subject: str) -> str:
        return f"{persona_id} <{username}> {subject}"

    @staticmethod
    def parse_data(data: str) -> tuple[vtypes.ID, vtypes.Email, str]:
        pattern = re.compile(r"(?P<persona_id>\d+) <(?P<username>.+)> (?P<subject>.+)")
        if result := pattern.fullmatch(data):
            return (
                vtypes.ID(int(result.group("persona_id"))),
                vtypes.Email(result.group("username")),
                result.group("subject"),
            )
        else:
            raise ValueError(f"Could not parse data: {data}")

    def format_secret(self, key: str) -> str:
        return f"{self.message_id}{key}"

    @staticmethod
    def parse_secret(secret: str) -> tuple[str, str]:
        # The message_id has 12 bytes, which is 16 characters in Base64.
        #  The key has 32 bytes, which is 43 characters plus 1 (padding) in Base64.
        pattern = re.compile(r"[a-zA-Z0-9-_=]{60}")
        if pattern.fullmatch(secret):
            return secret[:16], secret[16:]
        else:
            raise ValueError(f"Could not parse secret: {secret}")

    @staticmethod
    def create_message_id() -> vtypes.Base64:
        return vtypes.Base64(token_urlsafe(12))

    @staticmethod
    def _encrypt(data: str) -> tuple[str, str]:
        key = generate_encrytion_key()
        encrypted_data = get_encrypt(key)(data.encode("utf-8"))
        return (
            base64.b64encode(encrypted_data).decode("ascii"),
            key.decode("ascii"),
        )

    @staticmethod
    def _decrypt(data64: str, key: str) -> str:
        data = base64.b64decode(data64.encode("ascii"))
        return get_decrypt(key.encode("ascii"))(data).decode("utf-8")

    @classmethod
    def encrypt(
        cls, recipient: str, persona_id: vtypes.ID, username: vtypes.Email, subject: str
    ) -> tuple["Self", str]:
        data, key = cls._encrypt(cls.format_data(persona_id, username, subject))
        return (
            cls(
                id=vtypes.ID(-1),
                message_id=cls.create_message_id(),
                recipient=vtypes.Email(recipient),
                ctime=now(),
                encrypted_data=data,
            ),
            key,
        )

    def decrypt(self, key: str) -> None:
        try:
            decrypted = self._decrypt(self.encrypted_data, key)
        except Exception as e:
            raise CryptographyError(*e.args) from None
        self.persona_id, self.username, self.subject = self.parse_data(decrypted)

    def rotate(self, key: str | None = None) -> str:
        if self.persona_id is None:
            if key is None:
                raise ValueError("Need decryption key to rotate encryption.")
            self.decrypt(key)
        assert self.persona_id is not None
        assert self.username is not None
        assert self.subject is not None
        data = self.format_data(self.persona_id, self.username, self.subject)
        self.encrypted_data, new_key = self._encrypt(data)
        self.message_id = self.create_message_id()
        return new_key

    def get_sortkey(self) -> Sortkey:
        return self.recipient, self.ctime


class PersonaFlag(AbstractFlag):
    """Flags to store special metadata of Persona dataclasses."""

    # Raise an error if this flag is not true during instantiation
    mandatory_true_flag = auto()
    # This field is mandatory during external account creation.
    genesis_validate_creation_mandatory = auto()
    # This field is optional during external account creation.
    genesis_validate_creation_optional = auto()


@dataclasses.dataclass(kw_only=True)
class PersonaName:
    title: str | None = None
    nickname: str | None = None
    legal_given_names: str | None = None
    given_names: str = dataclasses.field(
        metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    family_name: str = dataclasses.field(
        metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    name_supplement: str | None = None
    show_legal_given_names: bool = False

    def get_forename(
        self, *, use_legal_name: bool = False, include_nickname: bool = False
    ) -> str:
        """Construct the forename according to the display name specification.

        The name specification can be found at the documentation page about
        "User Experience Conventions".
        """
        if use_legal_name and include_nickname:
            raise RuntimeError(n_("Invalid use of keyword parameters."))
        if use_legal_name:
            return self.legal_given_names or self.given_names
        if include_nickname:
            if not self.nickname:
                return self.given_names
            else:
                return f"{self.given_names} ({self.nickname or ''})"
        return self.given_names

    def get_name(
        self,
        *,
        use_legal_name: bool = False,
        include_nickname: bool = False,
        with_family_name: bool = True,
        with_titles: bool = False,
    ) -> str:
        """Format the name according to the display name specification

        For a full specification, which name variant should be used in which context, see
        the documentation page about "User Experience Conventions".
        """
        forename = self.get_forename(
            use_legal_name=use_legal_name, include_nickname=include_nickname
        )
        ret = []
        if with_titles and self.title:
            ret.append(self.title)
        ret.append(forename)
        if with_family_name:
            ret.append(self.family_name)
        if with_titles and self.name_supplement:
            ret.append(self.name_supplement)
        return " ".join(ret)

    # Sentinel object to mark redacted properties.
    REDACTED = cast(Any, object())

    def hasattr(self, attr: str) -> bool:
        return hasattr(self, attr) and getattr(self, attr) is not self.REDACTED

    def has(self, attr: str) -> bool:
        return self.hasattr(attr) and getattr(self, attr) is not None

    def is_true(self, attr: str) -> bool:
        return self.hasattr(attr) and getattr(self, attr) is True

    def is_false(self, attr: str) -> bool:
        return self.hasattr(attr) and getattr(self, attr) is False


@dataclasses.dataclass(kw_only=True)
class Persona(CdEDataclass):
    database_table: ClassVar[str] = "core.personas"

    id: vtypes.PersonaID

    # core
    is_active: bool = True
    is_archived: bool = False
    is_purged: bool = False

    # Retrieve realm bits to enable the dataclass to know if it is pure.
    is_ml_realm: bool = False
    is_assembly_realm: bool = False
    is_event_realm: bool = False
    is_cde_realm: bool = False

    def __post_init__(self) -> None:
        for field in dataclasses.fields(self):
            if PersonaFlag.mandatory_true_flag.in_field(field):
                if not getattr(self, field.name):
                    raise RuntimeError("User misses a mandatory realm.")

    @classmethod
    def get_status_bits(cls) -> set[str]:
        ret = set()
        for field in dataclasses.fields(cls):
            if field.name.startswith("is_"):
                ret.add(field.name)
        return ret

    def _get_user_roles(self) -> RoleSet:
        """Determine the users roles from their data bits.

        BEWARE! This cannot take admin roles into account, unless called on
        the 'PersonaStatus' subclass.

        BEWARE! This must not be used to determine the acting users privileges, only
        to determine the roles of a user to be acted upon.
        """
        return extract_roles(self.as_dict(), introspection_only=True)

    def get_user_realms(self) -> RealmSet:
        return Realms.from_user_roles(self._get_user_roles())

    @classmethod
    def get_field_defaults(cls) -> CdEDBObject:
        return {
            field.name: field.default
            for field in dataclasses.fields(cls)
            if field.default is not dataclasses.MISSING
        }


@dataclasses.dataclass(kw_only=True)
class PersonaStatus(Persona):
    # ml
    is_ml_admin: bool = False
    is_cdelokal_admin: bool = False

    # assembly
    is_assembly_admin: bool = False

    # event
    is_event_admin: bool = False
    is_complaint_admin: bool = False

    # cde
    is_member: bool = False
    is_searchable: bool = False
    is_cde_admin: bool = False
    is_core_admin: bool = False
    is_meta_admin: bool = False
    is_finance_admin: bool = False
    is_auditor: bool = False

    def get_user_roles(self) -> RoleSet:
        """
        Unlike the method of the parent class this has all the information it needs to
        fully determine the users roles.

        BEWARE! This still must not be used to determine the acting users privileges.
        """
        return self._get_user_roles()

    def get_session_roles(self) -> RoleSet:
        """
        Determine the roles of the acting user.

        Unlike 'get_user_roles' this is to be used for user sessions.
        """
        return extract_roles(self.as_dict(), introspection_only=False)

    @property
    def is_any_admin(self) -> bool:
        return self.get_user_roles().is_any_admin()

    def get_sortkey(self) -> Sortkey:
        return (self.id,)


@dataclasses.dataclass(kw_only=True)
class CorePersona(Persona, PersonaName):
    username: vtypes.Email = dataclasses.field(
        metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    # This does not include the ``password_hash`` for security reasons.
    # Do not include admin notes, get this via its own getter.

    @property
    def is_pure(self) -> bool:
        """Persona has no higher realm than the one associated to this class."""
        return False

    def get_sortkey(self) -> Sortkey:
        return (self.family_name, self.given_names)

    def to_database(self) -> CdEDBObject:
        ret = super().to_database()
        if any(val is self.REDACTED for val in ret.values()):
            raise RuntimeError
        return ret

    @classmethod
    def from_database(
        cls, data: CdEDBObject, allow_superfluous: bool = False
    ) -> "Self":
        """Create an instance from the dict returned from the database.

        The ideomatic approach is to retrieve the database fields via
        `query_one`, using `get_select_query` to construct the query,
        and put the return value in this function.

        For `query_all`, see `many_from_database`.

        :param allow_superfluous: If true, filter `data` to be a subset of `database_fields`.
        """
        if allow_superfluous:
            database_fields = set(cls.database_fields())
            data = {k: v for k, v in data.items() if k in database_fields}
        return super().from_database(data)

    def as_dict(self) -> dict[str, Any]:
        data = super().as_dict()
        return {k: v for k, v in data.items() if v != self.REDACTED}


@dataclasses.dataclass(kw_only=True)
class MlPersona(CorePersona):
    is_ml_realm: bool = dataclasses.field(
        default=False, metadata=PersonaFlag.mandatory_true_flag.as_dict
    )
    is_ml_admin: bool = False
    is_cdelokal_admin: bool = False

    @property
    def is_pure(self) -> bool:
        return not (self.is_assembly_realm or self.is_event_realm or self.is_cde_realm)


@dataclasses.dataclass(kw_only=True)
class AssemblyPersona(MlPersona):
    is_assembly_realm: bool = dataclasses.field(
        default=False, metadata=PersonaFlag.mandatory_true_flag.as_dict
    )
    is_assembly_admin: bool = False

    @property
    def is_pure(self) -> bool:
        return not (self.is_event_realm or self.is_cde_realm)


@dataclasses.dataclass(kw_only=True)
class PastEventPersona(MlPersona):
    is_event_realm: bool = dataclasses.field(
        default=False, metadata=PersonaFlag.mandatory_true_flag.as_dict
    )
    is_event_admin: bool = False
    is_complaint_admin: bool = False

    # Can only be True for CdEPersona, but are used heavily to determine visibility.
    is_member: bool = False
    is_searchable: bool = False

    @property
    def is_pure(self) -> bool:
        return not (self.is_assembly_realm or self.is_cde_realm)


@dataclasses.dataclass(kw_only=True)
class EventPersona(MlPersona):
    is_event_realm: bool = dataclasses.field(
        default=False, metadata=PersonaFlag.mandatory_true_flag.as_dict
    )
    is_event_admin: bool = False
    is_complaint_admin: bool = False

    # Can only be True for CdEPersona, but are used heavily to determine visibility.
    is_member: bool = False
    is_searchable: bool = False

    gender: const.Genders = dataclasses.field(
        metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    birthday: vtypes.Birthday = dataclasses.field(
        metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    telephone: vtypes.Phone | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_optional.as_dict
    )
    mobile: vtypes.Phone | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_optional.as_dict
    )
    address_supplement: str | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_optional.as_dict
    )
    address: str | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    postal_code: vtypes.PrintableASCII | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_optional.as_dict
    )
    location: str | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_mandatory.as_dict
    )
    country: vtypes.Country | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_optional.as_dict
    )
    pronouns: str | None = None
    pronouns_nametag: bool = False
    pronouns_profile: bool = False

    @property
    def is_pure(self) -> bool:
        return not (self.is_assembly_realm or self.is_cde_realm)

    def get_postal_address(self, rs: RequestState) -> list[str] | None:
        """Prepare address info for formatting.

        Addresses have some specific formatting wishes, so we are flexible
        in that we represent an address to be printed as a list of strings
        each containing one line. The final formatting is now basically join
        on line breaks.

        Returning None signals that we do not know the address of this persona.
        """
        name = self.get_name()
        ret = [name]
        if self.address_supplement:
            ret.append(self.address_supplement)
        if self.address:
            ret.append(self.address)
        if self.postal_code or self.location:
            ret.append(f"{self.postal_code or ''} {self.location or ''}".strip())
        country = rs.translations["de"].gettext(format_country_code(self.country or ""))
        ret.append(country)
        # Each persona has always a name and a country. However, during realm upgrades, it
        # may happen that some personas do not have an address even if its mandatory.
        if ret == [name, country]:
            return None
        return ret


@dataclasses.dataclass(kw_only=True)
class EventAssemblyPersona(AssemblyPersona, EventPersona):
    @property
    def is_pure(self) -> bool:
        return not self.is_cde_realm


@dataclasses.dataclass(kw_only=True)
class CdEPersona(EventAssemblyPersona):
    is_cde_realm: bool = dataclasses.field(
        default=False, metadata=PersonaFlag.mandatory_true_flag.as_dict
    )
    is_member: bool = False
    is_searchable: bool = False

    is_cde_admin: bool = False
    is_core_admin: bool = False
    is_meta_admin: bool = False
    is_finance_admin: bool = False
    is_auditor: bool = False

    show_address: bool = True
    show_address2: bool = True
    address_supplement2: str | None = None
    address2: str | None = None
    postal_code2: vtypes.PrintableASCII | None = None
    location2: str | None = None
    country2: vtypes.Country | None = None
    weblink: str | None = None
    specialisation: str | None = None
    affiliation: str | None = None
    timeline: str | None = None
    interests: str | None = None
    free_form: str | None = None
    balance: decimal.Decimal = decimal.Decimal()
    decided_search: bool = False
    trial_member: bool = False
    bub_search: bool = False
    foto: str | None = None
    paper_expuls: bool = True
    birth_name: str | None = dataclasses.field(
        default=None, metadata=PersonaFlag.genesis_validate_creation_optional.as_dict
    )
    donation: decimal.Decimal = decimal.Decimal()
    honorary_member: bool = False

    @property
    def is_pure(self) -> bool:
        return True

    @property
    def membership_fee_reference(self) -> str:
        """Generate the desired reference for membership fee payment.

        This is the "Verwendungszweck".
        """
        return "Mitgliedsbeitrag {gn} {fn}, {cdedbid}".format(  # noqa: UP032
            gn=asciificator(self.given_names),
            fn=asciificator(self.family_name),
            cdedbid=cdedbid_filter(self.id),
        )

    def calculate_ejection_deadline(self, period: CdEDBObject) -> datetime.date:
        """Helper to calculate when a membership will end."""
        if not CONFIG["PERIODS_PER_YEAR"] == 2:
            msg = f"{CONFIG['PERIODS_PER_YEAR']} periods per year not supported."
            _LOGGER.error(msg)
            return now().date()
        periods_left: int = self.balance // CONFIG["MEMBERSHIP_FEE"]
        if self.trial_member:
            periods_left += 1
        if period['balance_done']:
            periods_left += 1
        deadline = (period.get("semester_start") or now()).date().replace(day=1)
        # With our buffer zones around the expected semester start dates there
        # are 3 possible semesters within a year with different deadlines.
        if deadline.month in range(5, 11):
            # Start was two months before or 4 months after expected start for
            # summer semester, so we assume that we are in the summer semester.
            if periods_left % 2:
                deadline = deadline.replace(year=deadline.year + 1, month=2)
            else:
                deadline = deadline.replace(month=8)
        else:
            # Start was two months before or 4 months after expected start for
            # winter semester, so we assume that we are in a winter semester.
            if deadline.month in range(1, 5):
                # We are in the first semester of the year.
                deadline = deadline.replace(month=2)
            else:
                # We are in the last semester of the year.
                deadline = deadline.replace(year=deadline.year + 1, month=2)
            if periods_left % 2:
                deadline = deadline.replace(month=8)
        return deadline.replace(year=int(deadline.year + periods_left // 2))


if PersonaStatus.get_status_bits() != CdEPersona.get_status_bits():
    raise RuntimeError("Persona status bits got out of sync, adjust the dataclasses.")


@dataclasses.dataclass(kw_only=True)
class GenesisCase(CdEDataclass):
    database_table = "core.genesis_cases"
    _realm: ClassVar[Realms]

    # only changeable via separate frontend endpoint
    realm: Realms = dataclasses.field(metadata=Meta.input_update_exclude.as_dict)
    notes: str
    # an existing user issued a realm upgrade, which we model as a genesis case internally
    is_upgrade: bool = dataclasses.field(
        default=False, metadata=Meta.input_exclude.as_dict
    )
    status: const.GenesisStati = dataclasses.field(metadata=Meta.input_exclude.as_dict)
    ctime: datetime.datetime = dataclasses.field(metadata=Meta.input_exclude.as_dict)
    reviewer: vtypes.ID | None = dataclasses.field(
        default=None, metadata=Meta.input_exclude.as_dict
    )
    persona_id: vtypes.PersonaID | None = dataclasses.field(
        default=None, metadata=Meta.input_exclude.as_dict
    )

    persona: CorePersona

    # further information tied to the genesis case but not to persona dataclass
    attachment_hash: str | None = dataclasses.field(
        metadata=Meta.input_update_exclude.as_dict
    )
    pevent_id: int | None
    pcourse_id: int | None

    @classmethod
    def get_persona_class(cls) -> type[CorePersona]:
        # extracts the persona class from its type annotation,
        # since this is static information
        return {  # type: ignore[return-value]
            field.type for field in dataclasses.fields(cls) if field.name == "persona"
        }.pop()

    @classmethod
    def dataclass_fields(
        cls, *, only_meta: bool = False, only_persona: bool = False
    ) -> tuple[dataclasses.Field[Any], ...]:
        if only_meta and only_persona:
            raise RuntimeError

        meta_fields = [field for field in dataclasses.fields(cls)]
        if only_meta:
            return tuple(meta_fields)

        persona_class = cls.get_persona_class()
        # use always CdE persona as reference, to make sure we fetch
        # all data from the database and from requests
        if cls == GenesisCase:
            persona_class = CdEPersona
        persona_fields = [
            field
            for field in dataclasses.fields(persona_class)
            if (
                PersonaFlag.genesis_validate_creation_mandatory.in_field(field)
                or PersonaFlag.genesis_validate_creation_optional.in_field(field)
            )
        ]
        if only_persona:
            return tuple(persona_fields)

        return tuple([*meta_fields, *persona_fields])

    @classmethod
    def database_fields(
        cls, *, only_meta: bool = False, only_persona: bool = False
    ) -> list[str]:
        if only_meta and only_persona:
            raise RuntimeError
        ret = super().database_fields()
        if only_meta:
            database_fields = {
                field.name for field in cls.dataclass_fields(only_meta=True)
            }
            ret = [field for field in ret if field in database_fields]
        if only_persona:
            persona_fields = {
                field.name for field in cls.dataclass_fields(only_persona=True)
            }
            ret = [field for field in ret if field in persona_fields]
        return ret

    @classmethod
    def _is_validation_field_mandatory(
        cls, field: dataclasses.Field[Any], creation: bool
    ) -> bool | None:
        if creation:
            if PersonaFlag.genesis_validate_creation_mandatory.in_field(field):
                return True
            if PersonaFlag.genesis_validate_creation_optional.in_field(field):
                return False
        return super()._is_validation_field_mandatory(field, creation)

    def get_sortkey(self) -> Sortkey:
        return (self.ctime, *self.persona.get_sortkey())

    @classmethod
    def from_database(cls, data: CdEDBObject) -> "Self":
        realm = Realms(data["realm"])  # type: ignore[call-arg]
        # Dispatch data to correct dataclass based on realm.
        if data["is_upgrade"]:
            return GenesisUpgrade.from_database(data)  # type: ignore[return-value]
        elif realm == Realms.ml:
            return GenesisCaseMl.from_database(data)  # type: ignore[return-value]
        elif realm == Realms.event:
            return GenesisCaseEvent.from_database(data)  # type: ignore[return-value]
        elif realm == Realms.cde:
            return GenesisCaseCdE.from_database(data)  # type: ignore[return-value]
        else:
            raise RuntimeError

    def __lt__(self, other: "CdEDataclass") -> bool:
        # enable sorting of all genesis sub classes
        if not isinstance(other, GenesisCase):
            return NotImplemented
        return self._lt_inner(other)

    @classmethod
    def get_model_by_realm(cls, realm: Realms) -> type["GenesisCase"]:
        for subclass in cls.__subclasses__():
            if subclass._realm == realm:
                return subclass
        raise KeyError(realm)

    @property
    def relative_admin(self) -> Roles:
        return self.realm.admin_role

    def get_persona_upgrade(self) -> dict[str, Any]:
        """Dict to upgrade an existing persona as the final stage of a genesis case."""
        keys = {field.name for field in self.dataclass_fields(only_persona=True)}
        keys -= {'username'}
        proto_persona = self.persona.as_dict()
        ret = {key: proto_persona[key] for key in keys if proto_persona[key]}
        ret['id'] = self.persona_id
        return ret

    @abc.abstractmethod
    def get_persona_creation(self) -> CorePersona:
        """Dataclass to create a new persona as the final stage of a genesis case."""
        ...

    @classmethod
    def get_fields_per_realm(cls) -> dict[str, set[str]]:
        return {
            str(realm): {
                field.name
                for field in cls.get_model_by_realm(realm).dataclass_fields(
                    only_persona=True
                )
            }
            for realm in Realms.get_available_genesis_realms()
        }


@dataclasses.dataclass(kw_only=True)
class GenesisCaseMl(GenesisCase):
    _realm = Realms.ml
    persona: MlPersona

    @classmethod
    def from_database(cls, data: CdEDBObject) -> "Self":
        meta_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_meta=True)
        }
        persona_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_persona=True)
        }
        persona_data["id"] = None
        persona_data["is_ml_realm"] = True
        meta_data["persona"] = cls.get_persona_class().from_database(persona_data)
        # Skip the dataclass dispatching in GenesisCase.
        return super(GenesisCase, cls).from_database(meta_data)

    def get_persona_creation(self) -> MlPersona:
        return copy.deepcopy(self.persona)


@dataclasses.dataclass(kw_only=True)
class GenesisCaseEvent(GenesisCase):
    _realm = Realms.event
    persona: EventPersona

    @classmethod
    def from_database(cls, data: CdEDBObject) -> "Self":
        meta_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_meta=True)
        }
        persona_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_persona=True)
        }
        persona_data["id"] = None
        persona_data["is_ml_realm"] = persona_data["is_event_realm"] = True
        meta_data["persona"] = cls.get_persona_class().from_database(persona_data)
        # Skip the dataclass dispatching in GenesisCase.
        return super(GenesisCase, cls).from_database(meta_data)

    def get_persona_creation(self) -> EventPersona:
        return copy.deepcopy(self.persona)


@dataclasses.dataclass(kw_only=True)
class GenesisCaseCdE(GenesisCase):
    _realm = Realms.cde
    persona: CdEPersona
    attachment_hash: str = dataclasses.field(metadata=Meta.input_update_exclude.as_dict)

    @classmethod
    def from_database(cls, data: CdEDBObject) -> "Self":
        meta_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_meta=True)
        }
        persona_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_persona=True)
        }
        persona_data["id"] = None
        persona_data["is_ml_realm"] = persona_data["is_event_realm"] = True
        persona_data["is_assembly_realm"] = persona_data["is_cde_realm"] = True
        meta_data["persona"] = cls.get_persona_class().from_database(persona_data)
        # Skip the dataclass dispatching in GenesisCase.
        return super(GenesisCase, cls).from_database(meta_data)

    def get_persona_creation(self) -> CdEPersona:
        return copy.deepcopy(self.persona)


@dataclasses.dataclass(kw_only=True)
class GenesisUpgrade(GenesisCase):
    """Record the desire of an existing user to become a member.

    This enables event users to request cde realm.
    """

    _realm = Realms.cde

    notes: str = dataclasses.field(metadata=Meta.input_exclude.as_dict)
    realm: Realms = dataclasses.field(metadata=Meta.input_exclude.as_dict)
    persona_id: vtypes.PersonaID = dataclasses.field(
        metadata=Meta.input_exclude.as_dict
    )

    @classmethod
    def from_database(cls, data: CdEDBObject) -> "Self":
        meta_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_meta=True)
        }
        persona_data = {
            k: v for k, v in data.items() if k in cls.database_fields(only_persona=True)
        }
        persona_data["id"] = meta_data["persona_id"]
        meta_data["persona"] = cls.get_persona_class().from_database(persona_data)
        # Skip the dataclass dispatching in GenesisCase.
        return super(GenesisCase, cls).from_database(meta_data)

    def get_persona_creation(self) -> CorePersona:
        raise NotImplementedError


class _Headers(TypedDict):
    SUBJECT: email.headerregistry.UnstructuredHeader
    DATE: email.headerregistry.DateHeader
    FROM: email.headerregistry.AddressHeader
    TO: NotRequired[email.headerregistry.AddressHeader]
    CC: NotRequired[email.headerregistry.AddressHeader]
    BCC: NotRequired[email.headerregistry.AddressHeader]


@dataclasses.dataclass(kw_only=True)
class DebugEmail:
    Subject: str
    Date: datetime.datetime
    From: str
    sender: str
    To: str = ""
    CC: str = ""
    BCC: str = ""

    other_headers: dict[str, str] = dataclasses.field(
        default_factory=dict, metadata={"important": False}
    )

    body: str = dataclasses.field(metadata={"important": False})
    body_html: str = dataclasses.field(metadata={"important": False})

    filename: str | None = dataclasses.field(metadata={"important": False})

    @classmethod
    def _important_header_keys(cls) -> list[str]:
        return [
            field.name
            for field in dataclasses.fields(cls)
            if field.metadata.get("important", True)
        ]

    @property
    def important_headers(self) -> dict[str, str]:
        return {k: getattr(self, k) for k in self._important_header_keys()}

    @classmethod
    def from_file(cls, path: pathlib.Path) -> Self | pathlib.Path:
        try:
            message = email.message_from_bytes(
                path.read_bytes(), policy=email.policy.default
            )
            filename = path.stem
        except (FileNotFoundError, PermissionError):
            return path
        return cls.from_message(message, filename=filename)

    @classmethod
    def from_data(cls, data: str | bytes) -> Self:
        if isinstance(data, str):
            message = email.message_from_string(data, policy=email.policy.default)
        else:
            message = email.message_from_bytes(data, policy=email.policy.default)
        return cls.from_message(message)

    @classmethod
    def from_message(
        cls, message: email.message.EmailMessage, *, filename: str | None = None
    ) -> Self:
        hr = email.headerregistry.HeaderRegistry()
        headers: _Headers = {k.upper(): hr(k, v) for k, v in message.items()}  # type: ignore[assignment]

        return cls(
            Subject=str(headers["SUBJECT"]),
            Date=headers["DATE"].datetime or datetime.datetime.min,
            From=str(From) if (From := headers.get("FROM")) else "",
            sender=From.addresses[0].addr_spec if From else "",
            To=str(headers.get("TO", "")),
            CC=str(headers.get("CC", "")),
            BCC=str(headers.get("BCC", "")),
            other_headers={
                k: str(v)
                for k, v in headers.items()
                if k not in cls._important_header_keys()
            },
            body=(
                body_part.get_content()
                if (body_part := message.get_body(["plain"]))
                else ""
            ),
            body_html=(
                body_part.get_content()
                if (body_part := message.get_body(["html"]))
                else ""
            ),
            filename=filename,
        )

    def get_sortkey(self) -> Sortkey:
        return self.Date, self.Subject, self.From, self.To

    def __lt__(self, other: "CdEDataclass") -> bool:
        if not isinstance(other, self.__class__):
            return NotImplemented

        # Ensure natural sort. See xsorted for details.
        return tuple(map(collate, self.get_sortkey())) < tuple(
            map(collate, other.get_sortkey())
        )


@dataclasses.dataclass(kw_only=True)
class HeldMessage:
    request_id: int
    reason: str
    message: DebugEmail

    mailman_message: mailmanclient.restobjects.held_message.HeldMessage

    @property
    def important_headers(self) -> dict[str, str]:
        return {"Reason": self.reason, **self.message.important_headers}

    @classmethod
    def from_mailman(
        cls, mm_msg: mailmanclient.restobjects.held_message.HeldMessage
    ) -> Self:
        return cls(
            request_id=mm_msg.request_id,
            reason=mm_msg.reason,
            message=DebugEmail.from_data(mm_msg.msg),
            mailman_message=mm_msg,
        )
