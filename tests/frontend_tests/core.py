#!/usr/bin/env python3
import datetime
import random
import re
import urllib.parse
from collections.abc import Collection

import webtest

import cdedb.database.constants as const
import cdedb.models.core as models_core
import cdedb.models.droid as model_droid
import cdedb.models.event as models_event
from cdedb.common import (
    IGNORE_WARNINGS_NAME,
    CdEDBObject,
    GenesisDecision,
    PrivilegeError,
    get_hash,
    get_tor_exit_nodes,
    make_persona_name,
    now,
)
from cdedb.common.exceptions import CryptographyError, ParameterInvalidError
from cdedb.common.parse.util import Accounts
from cdedb.common.query import QueryOperators
from cdedb.common.query.log_filter import ChangelogLogFilter
from cdedb.common.roles import AdminViews, Realms, Roles, RoleSet
from cdedb.filter import cdedbid_filter, iban_filter
from tests.common import (
    ANONYMOUS,
    USER_DICT,
    FrontendTest,
    UserIdentifier,
    UserObject,
    as_users,
    execsql,
    get_user,
    prepsql,
    storage,
)


class TestCoreFrontend(FrontendTest):
    def test_login(self) -> None:
        for i, u in enumerate(("vera", "berta", "emilia")):
            with self.subTest(u=u):
                if i > 0:
                    self.setUp()
                user = USER_DICT[u]
                self.get("/")
                f = self.response.forms['loginform']
                f['username'] = user['username']
                f['password'] = user['password']
                self.submit(f, check_notification=False)
                self.assertPresence(user['given_names'], div='displayname', exact=True)

    def test_login_redirect(self) -> None:
        user = USER_DICT["berta"]
        self.get("/core/admins")  # could be any non-public page
        f = self.response.forms["loginform"]
        f["username"] = user["username"]
        f["password"] = user["password"]
        self.submit(f, check_notification=False)
        self.assertLogin(user["given_names"])
        self.assertTitle("Admin-Übersicht")

    @as_users("vera", "berta", "emilia", maintain_data=True)
    def test_logout(self) -> None:
        self.assertPresence(self.user['given_names'], div='displayname', exact=True)
        f = self.response.forms['logoutform']
        self.submit(f, check_notification=False, button="submitlogout")
        self.assertNonPresence(self.user['given_names'])
        self.assertIn('loginform', self.response.forms)

    @as_users("vera")
    def test_change_locale(self) -> None:
        # Test for german locale
        self.traverse({'description': 'Accounts verwalten'})
        self.assertPresence("Suchmaske", div='qf_title')
        self.assertNonPresence("Search Mask")
        # Test changing locale to english
        f = self.response.forms['changelocaleform']
        self.submit(f, 'locale', check_notification=False)
        self.assertPresence("Search Mask", div='qf_title')
        self.assertNonPresence("Suchmaske")
        # Test storing of locale (via cookie)
        self.traverse({'description': 'Members'}, {'description': 'Manage Users'})
        self.assertPresence("Search Mask", div='qf_title')
        self.assertNonPresence("Suchmaske")
        # Test changing locale back to german
        f = self.response.forms['changelocaleform']
        self.submit(f, 'locale', check_notification=False)
        self.assertPresence("Suchmaske", div='qf_title')
        self.assertNonPresence("Search Mask")

    @as_users("anton", "berta", "martin", maintain_data=True)
    def test_index(self) -> None:
        self.assertTitle("CdE-Datenbank")
        self.assertPresence("Meine Daten", div='sidebar')
        if self.user_in("anton", "berta"):
            self.assertPresence("Orga-Veranstaltungen", div='orga-box')
            if self.user_in("berta"):
                self.assertNonPresence("Log")
                self.assertNonPresence("Admin-Änderungen")
                self.assertNonPresence("Accounts verwalten")
                self.assertNonPresence("Aktivenforum 2000")
                self.assertPresence("Aktivenforum 2001", div='moderator-box')
                # Check if there is actually the correct request
                self.traverse({
                    'href': '/ml/mailinglist/7/management',
                    'description': "1 Abonnement-Anfrage",
                })
                self.traverse({'href': '/'})
                self.assertTitle("CdE-Datenbank")
                self.assertPresence("bereits angemeldet", div='event-box')
            else:
                self.assertPresence("Account-Log", div='sidebar')
                self.assertPresence("Admin-Änderungen", div='sidebar')
                self.assertPresence("Accounts verwalten", div='sidebar')
                self.assertPresence("Accounts verwalten", div='adminshowuser-box')
                self.assertPresence("Platin-Lounge", div='moderator-box')
                # Check moderation notification
                self.assertPresence("Moderatoren-Liste", div='moderator-box')
                self.traverse({
                    'href': '/ml/mailinglist/12/moderate',
                    'description': "3 E-Mails",
                })
                self.traverse({'href': '/'})
                self.assertTitle("CdE-Datenbank")
                self.assertPresence(
                    "bereits angemeldet, Bezahlung ausstehend", div='event-box'
                )
            self.assertPresence("Moderierte Mailinglisten", div='moderator-box')
            self.assertPresence("Orga-Veranstaltungen", div='orga-box')
            self.assertPresence("CdE-Party 2050", div='orga-box')
            self.assertNonPresence("Große Testakademie 2222", div='orga-box')
            self.assertPresence("Aktuelle Versammlungen", div='assembly-box')
            self.assertPresence("Internationaler Kongress", div='assembly-box')
        else:
            self.assertNonPresence("Moderierte Mailinglisten")
            self.assertNonPresence("Organisierte Veranstaltungen")
            self.assertNonPresence("Aktuelle Versammlungen")
        self.assertPresence("Aktuelle Veranstaltungen", div='event-box')
        self.assertPresence("Große Testakademie 2222", div='event-box')
        self.assertNonPresence("CdE-Party 2050", div='event-box')

    def test_anonymous_index(self) -> None:
        self.get('/')
        self.assertPresence("Anmelden")
        self.assertNonPresence("Meine Daten")

    @as_users(
        "annika",
        "martin",
        "nina",
        "vera",
        "werner",
        "katarina",
        "simon",
        "janis",
        maintain_data=True,
    )
    def test_sidebar(self) -> None:
        self.assertTitle("CdE-Datenbank")
        everyone = {
            "Index",
            "Übersicht",
            "Meine Daten",
            "Admin-Übersicht",
            "Kontakt",
        }
        genesis = {"Accountanfragen"}
        pending = {"Änderungen prüfen"}
        defect_email = {"Defekte Email-Adressen"}
        core_admin = {"Accounts verwalten", "Metadaten"}
        meta_admin = {"Admin-Änderungen"}
        log = {"Account-Log", "Änderungs-Log"}
        complaint_admin = {"Fallarchiv", "Fall-Log"}
        complaint_enforcer = {"Maßnahmenübersicht", "Fall-Unterstützer:innen"}
        complaint = complaint_admin | complaint_enforcer

        # admin of a realm without genesis cases
        if self.user_in('werner'):
            ins = everyone
            out = (
                pending
                | defect_email
                | genesis
                | core_admin
                | meta_admin
                | log
                | complaint
            )
        # event admin (genesis, review)
        elif self.user_in('annika'):
            ins = everyone | genesis | pending
            out = core_admin | meta_admin | log | defect_email | complaint
        # ml admin (genesis)
        elif self.user_in('nina'):
            ins = everyone | genesis | defect_email
            out = pending | core_admin | meta_admin | log | complaint
        # core admin
        elif self.user_in('vera'):
            ins = everyone | pending | genesis | core_admin | log | defect_email
            out = meta_admin | complaint
        # meta admin
        elif self.user_in('martin'):
            ins = everyone | meta_admin
            out = pending | genesis | core_admin | log | defect_email | complaint
        # auditor
        elif self.user_in('katarina'):
            ins = everyone | log
            out = pending | genesis | core_admin | meta_admin | defect_email | complaint
        # complaint admin
        elif self.user_in('simon'):
            ins = everyone | complaint
            out = pending | defect_email | core_admin | meta_admin | log
        elif self.user_in('janis'):
            ins = everyone | complaint_enforcer
            out = (
                pending | defect_email | core_admin | meta_admin | log | complaint_admin
            )
        else:
            self.fail("Please adjust users for this tests.")

        self.check_sidebar(ins, out)

    @prepsql(
        f"UPDATE core.personas SET birthday = '0001-01-01' WHERE id = {USER_DICT["garcia"]["id"]};"
        f"UPDATE core.changelog SET birthday = '0001-01-01' WHERE id = {USER_DICT["garcia"]["id"]};"
    )
    def test_missing_birthday(self) -> None:
        """Users are warned for missing birthday on login, and forced to set for event registration."""
        user = USER_DICT["garcia"]
        self.get("/")
        f = self.response.forms["loginform"]
        f["username"] = user["username"]
        f["password"] = user["password"]
        self.submit(f, check_notification=False)
        # consent decision
        self.assertTitle("Einwilligung zur Mitgliedersuche")
        f = self.response.forms["ackconsentform"]
        self.submit(f)
        # birthday warning
        self.assertTitle("Eigene Daten bearbeiten")
        self.assertNotification(
            "Um dich für Veranstaltungen anzumelden, benötigst du ein Geburtsdatum.",
            "warning",
        )
        # birthday error
        self.traverse("Veranstaltungen", "TripelAkademie", "Anmelden")
        self.assertTitle("Eigene Daten bearbeiten")
        self.assertNotification(
            "Um dich für Veranstaltungen anzumelden, benötigst du ein Geburtsdatum.",
            "error",
        )
        # birthday warning
        self.traverse("Index")
        self.assertNotification(
            "Um dich für Veranstaltungen anzumelden, benötigst du ein Geburtsdatum.",
            "warning",
        )

    @as_users(
        "anton",
        "berta",
        "charly",
        "daniel",
        "emilia",
        "ferdinand",
        "garcia",
        "inga",
        "janis",
        "kalif",
        "martin",
        "nina",
        "vera",
        "werner",
        "annika",
        "farin",
        "akira",
        maintain_data=True,
    )
    def test_showuser(self) -> None:
        self.traverse({'description': self.user['given_names']})
        self.assertTitle(self.user['default_name_format'])
        self.assertPresence(self.user['family_name'], div='title')

    @prepsql(
        f"""
        INSERT INTO {models_event.OtherDatabaseTables.caretakers} (event_id, persona_id) VALUES (2, 7);
        INSERT INTO {models_event.OtherDatabaseTables.checkin_helpers} (event_id, persona_id) VALUES (4, 7);
        """
    )
    @as_users("annika", "paul", "quintus", maintain_data=True)
    def test_showuser_events(self) -> None:
        if self.user_in("annika"):
            # event admins navigate via event page
            self.traverse("Veranstaltungen", "Große Testakademie", "Garcia Generalis")
        elif self.user_in("paul"):
            # core admin
            self.admin_view_profile("garcia")
        elif self.user_in("quintus"):
            # cde admin
            self.realm_admin_view_profile("garcia", "cde")

        self.traverse("Veranstaltungs-Daten")
        self.assertTitle("Garcia Generalis – Veranstaltungs-Daten")
        self.assertPresence("CyberTestAkademie Teilnahme", div="registration-list")
        # part names not shown for one-part events
        self.assertNonPresence("CyberTestAkademie: Teilnahme", div="registration-list")
        self.assertPresence("Große Testakademie", div="registration-list")
        self.assertPresence(
            "Warmup: Teilnahme, Erste Hälfte: Teilnahme, Zweite Hälfte: Teilnahme",
            div="registration-list",
        )

        self.assertPresence("Große Testakademie 2222: Orga", div="event-roles-list")
        self.assertPresence("CdE-Party 2050: Betreuer:in", div="event-roles-list")
        self.assertPresence("TripelAkademie: Checkin-Helfer:in", div="event-roles-list")

    @as_users("nina", "paul", "quintus", maintain_data=True)
    def test_showuser_mailinglists(self) -> None:
        if self.user_in("nina"):
            # Mailinglist admins come from management
            self.traverse(
                "Mailinglisten", "Allumfassende Liste", "Verwaltung", "Inga Iota"
            )
        elif self.user_in("paul"):
            self.admin_view_profile("inga")
        elif self.user_in("quintus"):
            # Relative admins may see this page
            self.realm_admin_view_profile("inga", "cde")

        self.traverse("Mailinglisten-Daten")
        self.assertTitle("Inga Iota – Mailinglisten-Daten")
        self.assertPresence("inga@example.cde", div='contact-email')
        self.assertPresence(
            "CdE-Info E-Mail: inga-papierkorb@example.cde", div="ml-subscriptions"
        )
        self.assertPresence("Kampfbrief-Kommentare (geblockt)", div="ml-subscriptions")
        self.assertNonPresence("Witz des Tages", div="ml-subscriptions")
        self.assertPresence("Gutscheine", div="moderated-mls")
        self.assertNonPresence("CdE-Info", div="moderated-mls")

    @as_users("viktor", "paul", "quintus", maintain_data=True)
    def test_showuser_assemblies(self) -> None:
        if self.user_in("viktor"):
            self.traverse("Versammlungen", "Archiv-Sammlung", "Werner Wahlleitung")
        elif self.user_in("paul"):
            self.admin_view_profile("werner")
        elif self.user_in("quintus"):
            # Relative admins may see this page
            self.realm_admin_view_profile("werner", "cde")

        self.traverse("Versammlungs-Daten")
        self.assertTitle("Werner Wahlleitung – Versammlungs-Daten")
        self.assertPresence("Internationaler Kongress", div="attended-assemblies")
        self.assertNonPresence("Archiv-Sammlung", div="attended-assemblies")
        self.assertNonPresence(
            "Kanonische Beispielversammlung", div="attended-assemblies"
        )
        self.assertPresence("Internationaler Kongress", div="presided-assemblies")
        self.assertPresence("Archiv-Sammlung", div="presided-assemblies")
        self.assertNonPresence(
            "Kanonische Beispielversammlung", div="presided-assemblies"
        )

    @as_users("anton")
    def test_user_archived(self) -> None:
        def _check_redirected_profile() -> None:
            self.follow()
            self.assertTitle("Hades Hell")
            self.assertPresence("Account ist archiviert.", div='notifications')

        # The history is available
        self.get('/core/persona/8/history')
        self.assertTitle("Änderungshistorie von Hades Hell")
        self.assertPresence("Account ist archiviert.", div='static-notifications')
        self.get('/core/persona/8/events')
        self.assertTitle("Hades Hell – Veranstaltungs-Daten")
        self.assertPresence("Account ist archiviert.", div='static-notifications')
        self.get('/core/persona/8/mailinglists')
        self.assertTitle("Hades Hell – Mailinglisten-Daten")
        self.assertPresence("Account ist archiviert.", div='static-notifications')
        self.get('/core/persona/8/assemblies')
        self.assertTitle("Hades Hell – Versammlungs-Daten")
        self.assertPresence("Account ist archiviert.", div='static-notifications')
        self.get('/core/persona/8/adminchange')
        _check_redirected_profile()
        self.get('/core/persona/8/privileges')
        _check_redirected_profile()
        self.get('/core/persona/8/promote')
        _check_redirected_profile()
        self.get('/core/persona/8/membership/change')
        _check_redirected_profile()
        self.get('/core/persona/8/balance/change')
        _check_redirected_profile()
        self.get('/core/persona/8/foto/change')
        _check_redirected_profile()
        self.get('/core/persona/8/username/adminchange')
        _check_redirected_profile()
        self.post('/core/persona/8/activity/change', {'activity': False})
        _check_redirected_profile()

    @as_users("charly", "emilia", "janis", maintain_data=True)
    def test_showuser_self(self) -> None:
        name = make_persona_name(self.user)  # type: ignore[arg-type]
        self.get('/core/self/show')
        self.assertTitle(name)
        if not self.user_in("janis"):  # Janis is no event user
            self.get('/core/self/events')
            self.assertTitle(f"{name} – Veranstaltungs-Daten")
        self.get('/core/self/mailinglists')
        self.assertTitle(f"{name} – Mailinglisten-Daten")
        # Check there are no links
        self.traverse({'description': self.user['given_names']})
        self.assertNonPresence("Veranstaltungs-Daten")
        self.assertNonPresence("Mailinglisten-Daten")
        self.assertNonPresence("vCard")

    @storage
    @as_users("inga")
    def test_vcard(self) -> None:
        # we test here only if the presented vcard is kind of correct and whether
        # hidden address details are excluded. *When* a vcard
        # should be present is tested in the privacy tests.
        self.traverse(
            {'description': 'Mitglieder'}, {'description': 'CdE-Mitglied suchen'}
        )
        f = self.response.forms['membersearchform']
        f['qval_given_names,searchable_legal_given_names,nickname'] = "Berta"
        self.submit(f)

        self.assertTitle(USER_DICT['berta']['default_name_format'])
        self.traverse({'description': 'VCard'})
        vcard = [
            "BEGIN:VCARD",
            "VERSION:3.0",
            "ADR;TYPE=intl,home,postal,pref:;;;Utopia;;34576;Deutschland",
            (
                "ADR;TYPE=intl,home,postal:;;Strange Road 9 3/4;"
                "Foreign City;;8XA 45-$;Vereinigtes Königreich"
            ),
            "BDAY:1981-02-11",
            "EMAIL:berta@example.cde",
            "FN:Bertå Beispiel",
            "N:Beispiel;Bertå;;Dr.;MdB",
            "NICKNAME:Bindi",
            "TEL;TYPE=HOME:+495432987654321",
            "TEL;TYPE=CELL:+4916312345678",
            "PHOTO;ENCODING=b;TYPE=PNG:iVBOR",  # truncated base64 encoded image
            "END:VCARD",
        ]
        for line in vcard:
            self.assertIn(line, self.response.text)

        self.get("/core/self/show")
        self.follow()
        self.traverse("QR")
        # our modal javascript in cdedb_helper.js relies on xml content type
        self.assertEqual(self.response.content_type, "image/svg+xml")

    @as_users("vera")
    def test_toggle_admin_views(self) -> None:
        self.app.set_cookie(AdminViews.cookie_name(), "")
        # Core Administration
        self.get('/')
        self.assertNoLink("/core/meta")
        # Submit the adminviewstoggleform with the right button
        self._click_admin_view_button(
            re.compile(r"Index-Administration"), current_state=False
        )
        self.traverse({'href': '/core/meta'}, {'href': '/'})
        self.assertNoLink("/core/search/user")  # Should not have an effect here
        self._click_admin_view_button(
            re.compile(r"Index-Administration"), current_state=True
        )
        self.assertNoLink("/core/meta")

        # No meta administration for vera
        button = self.response.html.find(id="adminviewstoggleform").find(
            text=re.compile(r"Admin-Administration")
        )
        self.assertIsNone(button)

        # user review forms
        self.assertNoLink('/core/genesis/list')
        self.assertNoLink('/core/changelog/list')
        self._click_admin_view_button(
            re.compile(r"Account-Review"), current_state=False
        )
        self.traverse({'href': '/core/genesis/list'}, {'href': '/core/changelog/list'})

        # user administration
        # No adminshowuserform present
        self.assertNotIn('adminshowuserform', self.response.forms)
        self.assertNoLink('/core/changelog/view')

        self._click_admin_view_button(
            re.compile(r"Account-Administration"), current_state=False
        )
        self.traverse(
            {'href': '/core/changelog/view'},
            {'href': '/cde/'},
            {'href': '/cde/search/user'},
        )
        # Now, the adminshowuserform is present, so we can navigate to Berta
        self.admin_view_profile('berta')

        # Test some of the admin buttons
        self.response.click(href='/username/adminchange')
        self.response.click(href=re.compile(r'\d+/adminchange'))
        self.response.click(href='/membership/change')
        # Disable the User admin view. No buttons should be present anymore
        self._click_admin_view_button(
            re.compile(r"Account-Administration"), current_state=True
        )
        self.assertNoLink('/username/adminchange')
        self.assertNoLink(re.compile(r'\d+/adminchange'))
        self.assertNoLink('/membership/change')
        # We shouldn't even see realms and account balance anymore
        self.assertNonPresence('Bereiche')
        self.assertNonPresence('12,50€')
        self.assertNotIn('activitytoggleform', self.response.forms)
        self.assertNotIn('sendpasswordresetform', self.response.forms)

    @as_users("vera")
    def test_adminshowuser(self) -> None:
        self.admin_view_profile('berta')
        self.assertTitle("Bertå Beispiel")
        self.assertTitle(USER_DICT['berta']['default_name_format'])
        self.assertPresence(
            "Bei Überweisungen aus dem Ausland achte bitte", div='copy-paste-template'
        )

        self.admin_view_profile('emilia')
        self.assertTitle(USER_DICT['emilia']['default_name_format'])
        self.assertNonPresence("Bei Überweisungen aus dem Ausland achte bitte")

        self.admin_view_profile('hades')
        self.assertTitle(USER_DICT['hades']['default_name_format'])
        self.assertNotification("Der Account ist archiviert", 'info', static=True)

    @as_users("berta")
    def test_member_profile_past_events(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'description': "PfingstAkademie 2014"},
        )
        self.assertTitle("PfingstAkademie 2014")
        self.traverse(
            {'description': self.user['given_names']},
            {'description': "Swish -- und alles ist gut"},
        )
        self.assertTitle("Swish -- und alles ist gut (PfingstAkademie 2014)")

    @as_users("daniel", "emilia", maintain_data=True)
    def test_event_profile_past_events(self) -> None:
        self.traverse({'href': '/core/self/show'})
        self.assertPresence("PfingstAkademie 2014")
        self.assertPresence("Goethe zum Anfassen")
        self.assertNoLink(content="PfingstAkademie 2014")
        self.assertNoLink(content="Goethe zum Anfassen")

    @as_users("berta")
    def test_cppaymentinformation(self) -> None:
        self.traverse({'href': '/core/self/show'})
        self.assertNonPresence("Bei Überweisungen aus dem Ausland achte bitte")

    @prepsql(
        "UPDATE core.personas SET family_name = 'Test';"
        "DELETE FROM ml.moderators WHERE id != 2;"
    )
    def test_selectpersona(self) -> None:
        core_admins = {"anton", "akira", "farin", "vera", "paul"}
        cde_admins = {"anton", "akira", "quintus", "farin", "vera", "ferdinand", "olaf"}
        event_admins = {"anton", "akira", "annika", "ferdinand"}
        assembly_admins = {"anton", "akira", "ferdinand", "viktor"}
        ml_admins = {"anton", "akira", "nina", "ferdinand"}
        complaint_admins = {"anton", "akira", "simon"}
        cdelokal_admins = {"ludwig"}
        meta_admins = {"martin"}
        auditors = {"katarina"}
        presiders = {"werner"}
        orgas = {"garcia", "emilia", "anton", "akira", "berta"}
        moderators = {"janis"}
        caretakers: set[str] = set()

        all_users = list(USER_DICT)
        sessionkeys = {}
        for user_nick, user in USER_DICT.items():
            if not user["username"]:
                continue
            sessionkeys[user_nick] = self.core.login(
                ANONYMOUS, user["username"], user["password"], ip="127.0.0.0"
            )

        def url(
            kind: str, phrase: str = "Test", *, aux: int | str | None = None
        ) -> str:
            return f"/core/persona/select?kind={kind}&phrase={phrase}&aux={aux or ''}"

        def check_kind(
            kind: str,
            allow: set[str],
            *,
            allow_username: bool = False,
            max_len: int = 12,
            ins: Collection[str] = (),
            outs: Collection[str] = (),
            aux: int | None = None,
        ) -> None:
            for user in all_users:
                if not sessionkeys.get(user):
                    continue
                with self.subTest(user=user, kind=kind):
                    self.app.set_cookie('sessionkey', sessionkeys[user])
                    if user in allow:
                        self.get(url(kind, aux=aux))
                        result = set(p["id"] for p in self.response.json["personas"])
                        expected_len = min(max_len, 12 if user in core_admins else 3)
                        self.assertEqual(expected_len, len(result))
                        if allow_username:
                            self.assertTrue(
                                all(
                                    "email" in p for p in self.response.json["personas"]
                                ),
                                "E-Mail unexpectedly not returned.",
                            )
                        else:
                            self.assertFalse(
                                any(
                                    "email" in p for p in self.response.json["personas"]
                                ),
                                "E-Mail unexpectedly returned.",
                            )
                        for hit in ins:
                            name = urllib.parse.quote_plus(
                                USER_DICT[hit]["given_names"]
                            )
                            self.get(url(kind, name, aux=aux))
                            self.assertEqual(1, len(self.response.json["personas"]))
                        for miss in outs:
                            name = urllib.parse.quote_plus(
                                USER_DICT[miss]["given_names"]
                            )
                            self.get(url(kind, name, aux=aux))
                            self.assertEqual([], self.response.json["personas"])

                        self.get(url(kind, "@exam", aux=aux))
                        if allow_username:
                            self.assertEqual(
                                expected_len, len(self.response.json["personas"])
                            )
                        else:
                            self.assertEqual([], self.response.json["personas"])
                    else:
                        self.get(url(kind, aux=aux), status=403)

        check_kind(
            "admin_persona",
            core_admins
            | cde_admins
            | complaint_admins
            | ml_admins
            | meta_admins
            | auditors,
            allow_username=True,
            ins=(
                "anton",
                "berta",
                "charly",
                "daniel",
                "emilia",
                "farin",
                "garcia",
                "inga",
                "janis",
                "kalif",
                "martin",
            ),
            outs=("hades",),
        )
        check_kind(
            "admin_all_users",
            core_admins | complaint_admins | ml_admins,
            allow_username=True,
            ins=("hades",),
        )
        check_kind(
            "cde_user",
            cde_admins | auditors,
            allow_username=True,
            outs=("kalif", "janis", "emilia"),
        )
        check_kind(
            "past_event_user",
            cde_admins | event_admins | auditors,
            ins=("hades",),
            outs=("kalif", "janis"),
        )
        check_kind(
            "pure_assembly_user",
            presiders | assembly_admins,
            ins=("kalif",),
            outs=("berta", "janis"),
        )
        check_kind(
            "assembly_user",
            presiders | assembly_admins | auditors,
            ins=("berta", "kalif"),
            outs=("janis",),
        )
        check_kind(
            "event_user",
            orgas | caretakers | event_admins | auditors,
            ins=("berta", "emilia"),
            outs=("kalif", "janis"),
        )
        check_kind(
            "ml_user",
            core_admins
            | cde_admins
            | event_admins
            | auditors
            | assembly_admins
            | ml_admins
            | cdelokal_admins
            | moderators,
            outs=("hades",),
        )
        check_kind(
            "pure_ml_user",
            ml_admins,
            allow_username=True,
            max_len=2,
            outs=("berta", "emilia", "kalif"),
            ins=("janis",),
        )
        check_kind(
            "ml_subscriber",
            allow=ml_admins | moderators,
            allow_username=True,
            max_len=9,
            aux=2,
        )

        self.app.set_cookie('sessionkey', sessionkeys["anton"])
        # Check empty return on invalid kind.
        self.get(url("invalid"))
        self.assertEqual({}, self.response.json)
        # Check error on missing aux value.
        self.get(url("ml_subscriber"), status=400)
        # Check empty return on invalid aux value.
        self.get(url("ml_subscriber", aux="invalid"))
        self.assertEqual({}, self.response.json)

    def test_selectpersona_ids(self) -> None:
        with self.switch_user("paul"):
            self.get('/core/persona/select?kind=admin_persona&phrase=DB-2-7')
            expectation = (2,)
            reality = tuple(e['id'] for e in self.response.json['personas'])
            self.assertEqual(expectation, reality)
            self.get('/core/persona/select?kind=ml_user&phrase=14')
            expectation = (14,)
            reality = tuple(e['id'] for e in self.response.json['personas'])
            self.assertEqual(expectation, reality)
            self.get("/")

        with self.switch_user("inga"):
            # search by ID only for admins, not moderators
            self.get('/core/persona/select?kind=ml_user&phrase=DB-2-7')
            reality = tuple(e['id'] for e in self.response.json['personas'])
            self.assertEqual(tuple(), reality)
            # too short search phrase
            self.get('/core/persona/select?kind=ml_subscriber&aux=54&phrase=14')
            self.assertEqual({}, self.response.json)
            self.get("/")

        with self.switch_user("nina"):
            self.get('/core/persona/select?kind=ml_subscriber&aux=1&phrase=DB-1-9')
            self.assertEqual([1], [e['id'] for e in self.response.json['personas']])
            self.get('/core/persona/select?kind=ml_subscriber&aux=1&phrase=1')
            self.assertEqual([1], [e['id'] for e in self.response.json['personas']])
            self.get('/core/persona/select?kind=ml_subscriber&aux=54&phrase=A')
            self.assertEqual({}, self.response.json)
            self.get("/")

    @as_users("vera")
    def test_adminshowuser_advanced(self) -> None:
        # unique result - non-archived users
        for phrase, user in (
            ("DB-2-7", USER_DICT['berta']),
            ("2", USER_DICT['berta']),
            ("Bertålotta Beispiel", USER_DICT['berta']),
            ("berta@example.cde", USER_DICT['berta']),
            ("anton@example.cde", USER_DICT['anton']),
            ("Utopia", USER_DICT['berta']),
        ):
            self.traverse({'href': '^/$'})
            f = self.response.forms['adminshowuserform']
            f['phrase'] = phrase
            self.submit(f)
            self.assertTitle(user['default_name_format'])
        # archived user
        self.traverse({'href': '^/$'})
        f = self.response.forms['adminshowuserform']
        f['phrase'] = "Hades"
        f['include_archived'].checked = True
        self.submit(f)
        self.assertTitle(USER_DICT['hades']['default_name_format'])

        # no results
        self.traverse({'href': '^/$'})
        f = self.response.forms['adminshowuserform']
        f['phrase'] = "nonsense asorecuhasoecurhkgdgdckgdoao"
        f['include_archived'].checked = True
        self.submit(f)
        self.assertTitle("CdE-Datenbank")
        self.assertNotification("Kein Account gefunden.", 'warning')
        self.traverse({'href': '^/$'})

        # multiple results - non-archived users
        f = self.response.forms['adminshowuserform']
        f['phrase'] = "ad"
        f['include_archived'].checked = False
        self.submit(f)
        self.assertTitle("Allgemeine Accountverwaltung")
        self.assertPresence("Anton", div='query-result')
        self.assertPresence("Beispiel", div='query-result')
        self.assertPresence("Charly", div='query-result')
        self.assertPresence("Garcia", div='query-result')
        self.assertPresence("Inga", div='query-result')
        self.assertPresence("Rowena", div='query-result')
        self.assertPresence("Annika", div='query-result')
        self.assertNonPresence("Hades", div='query-result')
        f = self.response.forms['queryform']

        # Including archived users
        self.traverse({'href': '^/$'})
        f = self.response.forms['adminshowuserform']
        f['phrase'] = "ad"
        f['include_archived'].checked = True
        self.submit(f)
        self.assertTitle("Allgemeine Accountverwaltung")
        self.assertPresence("Anton", div='query-result')
        self.assertPresence("Beispiel", div='query-result')
        self.assertPresence("Charly", div='query-result')
        self.assertPresence("Garcia", div='query-result')
        self.assertPresence("Inga", div='query-result')
        self.assertPresence("Rowena", div='query-result')
        self.assertPresence("Annika", div='query-result')
        self.assertPresence("Hades", div='query-result')
        f = self.response.forms['queryform']

    @as_users("vera", "berta", "garcia", "daniel")
    def test_changedata(self) -> None:
        self.traverse(
            {'description': self.user['given_names']}, {'description': 'Bearbeiten'}
        )
        f = self.response.forms['changedataform']
        f['nickname'] = "Zelda"
        f['location2'] = "Hyrule"
        f['country2'] = "HY"
        f['specialisation'] = "Okarinas"
        if self.user_in("daniel"):
            self.submit(f, check_notification=False)
            # Invalid postal code
            f = self.response.forms['changedataform']
            f[IGNORE_WARNINGS_NAME].checked = True
        if self.user_in("vera"):
            self.submit(f, check_notification=False, check_mandatory_filled=False)
            msg = "Die Angabe einer Adresse ist verpflichtend."
            self.assertValidationError('address', msg)
            self.assertValidationError('location', msg)
            f['address'] = "Hinter der Geheimtür 3"
            f['location'] = "Ganondorfs Versteck"
            f['country'] = "HY"
        self.submit(f)
        self.assertTitle(f"{self.user['given_names']} {self.user['family_name']}")
        self.assertPresence("Hyrule", div='address2')
        self.assertPresence("Okarinas", div='additional')
        self.assertPresence("(Zelda)", div='personal-information')

    @as_users("daniel")
    def test_changedata_lastschrift(self) -> None:
        # create a new lastschrift
        with self.switch_user("anton"):
            self.admin_view_profile("daniel")
            self.assertNonPresence("Lastschrift")
            self.traverse("Neue Einzugsermächtigung …", "Anlegen")
            f = self.response.forms["createlastschriftform"]
            f["donation"] = "25"
            f["iban"] = "DE26370205000008068900"
            self.submit(f)
        # check that the lastschrift is visible
        self.traverse("Meine Daten")
        self.assertTitle("Daniel Dino")
        self.assertPresence("Einzugsermächtigung", div="lastschrift")
        # check changing is possible
        self.traverse("Bearbeiten")
        f = self.response.forms['changedataform']
        self.submit(f, check_notification=False)
        # Invalid postal code
        f = self.response.forms['changedataform']
        f[IGNORE_WARNINGS_NAME].checked = True
        self.submit(f)

    @as_users("vera")
    def test_automatic_country(self) -> None:
        self.admin_view_profile('annika')
        self.traverse({'description': 'Bearbeiten'})
        f = self.response.forms['changedataform']
        f['location2'] = "Kabul"
        self.submit(f)
        self.assertTitle("Annika Akademieteam")
        self.assertNonPresence("Afghanistan")
        self.assertPresence("Deutschland", div='address2')

    @as_users("vera")
    def test_adminchangedata_other(self) -> None:
        self.admin_view_profile('berta')
        self.traverse({'description': 'Bearbeiten'})
        self.assertTitle("Bertå Beispiel bearbeiten")
        f = self.response.forms['changedataform']
        f['nickname'] = "Zelda"
        f['birthday'] = "3.4.1933"
        self.submit(f)
        self.assertPresence("(Zelda)", div='personal-information')
        self.assertTitle("Bertå Beispiel")
        self.assertPresence("03.04.1933", div='personal-information')

    @as_users("vera")
    def test_adminchangedata_self(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'href': '/core/persona/22/adminchange'},
        )
        self.assertTitle("Vera Verwaltung bearbeiten")
        f = self.response.forms['changedataform']
        f['nickname'] = "Zelda"
        f['birthday'] = "3.4.1933"
        self.submit(f)
        self.assertPresence("(Zelda)", div='personal-information')
        self.assertTitle("Vera Verwaltung")
        self.assertPresence("03.04.1933", div='personal-information')

    @as_users("vera", "berta", "emilia", maintain_data=True)
    def test_change_password_zxcvbn(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'description': 'Passwort ändern'},
        )
        # Password one: Common English words
        new_password: str = 'dragonSecret'
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password",
            "Das ist ähnlich zu einem häufig genutzten Passwort.",
            notification="Passwort ist zu schwach.",
        )
        self.assertPresence(
            'Füge ein oder zwei weitere Wörter hinzu. Unübliche Wörter sind besser.'
        )
        # Password two: Repeating patterns
        new_password = 'dfgdfg123'
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password",
            'Wiederholungen wie „abcabcabc“ sind nur geringfügig'
            ' schwieriger zu erraten als „abc“.',
            notification="Passwort ist zu schwach.",
        )
        self.assertPresence(
            'Füge ein oder zwei weitere Wörter hinzu. Unübliche Wörter sind besser.'
        )
        self.assertPresence('Vermeide Wiederholungen von Wörtern und Buchstaben.')
        # Password three: Common German words
        new_password = 'wurdeGemeinde'
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password",
            'Füge ein oder zwei weitere Wörter hinzu. Unübliche Wörter sind besser.',
            notification="Passwort ist zu schwach.",
        )
        self.assertPresence('Großschreibung hilft nicht wirklich.')
        # Password four: German umlauts
        new_password = 'überwährend'
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password",
            'Füge ein oder zwei weitere Wörter hinzu. Unübliche Wörter sind besser.',
            notification="Passwort ist zu schwach.",
        )
        # Password five: User-specific passwords
        new_password = (
            self.user['given_names'].replace('-', ' ').split()[0]
            + self.user['family_name'].replace('-', ' ').split()[0]
        )
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password", "", notification="Passwort ist zu schwach."
        )
        # Password six+seven: CdE-specific passwords
        new_password = "cdeakademie"
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password", "", notification="Passwort ist zu schwach."
        )
        new_password = "duschorgie"
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password", "", notification="Passwort ist zu schwach."
        )

    @as_users("vera", "ferdinand")
    def test_change_password_zxcvbn_admin(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'description': 'Passwort ändern'},
        )
        # Strong enough for normal users, but not for admins
        new_password = 'phonebookbread'
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertNonPresence('Passwort geändert.')
        self.assertValidationError(
            "new_password",
            "Passwort ist zu schwach für einen Admin-Account.",
            notification="Passwort ist zu schwach.",
        )

    @as_users("berta", "emilia", maintain_data=True)
    def test_change_password_zxcvbn_noadmin(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'description': 'Passwort ändern'},
        )
        # Strong enough for normal users, but not for admins
        new_password = 'phonebookbread'
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)
        self.assertPresence('Passwort geändert.', div="notifications")

    @as_users("vera", "berta", "emilia", maintain_data=True)
    def test_change_password(self) -> None:
        user = self.user
        new_password = 'krce84#(=kNO3xb'
        self.traverse(
            {'description': self.user['given_names']},
            {'description': 'Passwort ändern'},
        )

        # non-matching password
        f = self.response.forms['passwordchangeform']
        f['old_password'] = 'wrongpassword'
        f['new_password'] = new_password
        f['new_password2'] = 'something else'
        self.submit(f, check_notification=False)
        self.assertValidationError(
            'new_password',
            "Passwörter stimmen nicht überein.",
            notification="Passwörter stimmen nicht überein.",
        )
        self.assertValidationError(
            'new_password2',
            "Passwörter stimmen nicht überein.",
            notification="Passwörter stimmen nicht überein.",
        )

        # wrong old password
        f = self.response.forms['passwordchangeform']
        f['old_password'] = 'wrongpassword'
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f, check_notification=False)
        self.assertValidationError(
            'old_password', "Passwort falsch.", notification="Passwort ist falsch."
        )

        # everything correct
        f = self.response.forms['passwordchangeform']
        f['old_password'] = self.user['password']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)

        self.logout()
        self.assertNonPresence(self.user['given_names'])
        self.login(self.user)
        self.assertIn('loginform', self.response.forms)
        new_user = dict(user)
        new_user['password'] = new_password
        self.login(new_user)
        self.assertNotIn('loginform', self.response.forms)
        self.assertLogin(self.user['given_names'])

    def test_reset_password(self) -> None:
        new_passwords = {
            "good": "krce63koLe#$e",
            "bad": "dragonSecret",
        }
        for key, val in new_passwords.items():
            for i, u in enumerate(("anton", "berta", "emilia", "ferdinand")):
                with self.subTest(u=u):
                    self.setUp(prepsql="DELETE FROM core.email_states")
                    user = USER_DICT[u]
                    self.get('/')
                    self.traverse({'description': 'Passwort zurücksetzen'})
                    self.assertTitle("Passwort zurücksetzen")
                    f = self.response.forms['passwordresetform']
                    f['email'] = user['username']
                    self.submit(f)
                    self.assertTitle("CdE-Datenbank")
                    if u in {"anton", "ferdinand"}:
                        text = self.fetch_mail_content()
                        self.assertNotIn('[1]', text)
                        self.assertIn('Sicherheitsgründe', text)
                        continue
                    link = self.fetch_link()
                    self.get(link)
                    self.assertTitle("Neues Passwort setzen")
                    f = self.response.forms['passwordresetform']
                    f['new_password'] = val
                    f['new_password2'] = val
                    if key == 'good':
                        self.submit(f)
                        self.login(user)
                        self.assertIn('loginform', self.response.forms)
                        new_user = dict(user)
                        new_user['password'] = val
                        self.login(new_user)
                        self.assertNotIn('loginform', self.response.forms)
                        self.assertLogin(user['given_names'])
                    elif key == 'bad':
                        self.submit(f, check_notification=False)
                        self.assertNonPresence('Passwort zurückgesetzt.')
                        self.assertValidationError(
                            "new_password",
                            "Das ist ähnlich zu einem häufig genutzten Passwort.",
                            notification="Passwort ist zu schwach.",
                        )

    @prepsql("DELETE FROM core.email_states")
    def test_repeated_password_reset(self) -> None:
        new_password = "krce63koLe#$e"
        user = USER_DICT["berta"]
        self.get('/')
        self.traverse({'description': 'Passwort zurücksetzen'})
        f = self.response.forms['passwordresetform']
        f['email'] = user['username']
        self.submit(f)
        link = self.fetch_link()
        # First reset should work
        self.get(link)
        self.assertTitle("Neues Passwort setzen")
        f = self.response.forms['passwordresetform']
        f['new_password'] = new_password
        f['new_password2'] = 'something else'
        self.submit(f, check_notification=False)
        self.assertPresence("Passwörter stimmen nicht überein.", div='notifications')
        self.assertValidationError(
            'new_password',
            "Passwörter stimmen nicht überein.",
            notification="Passwörter stimmen nicht überein.",
        )
        self.assertValidationError(
            'new_password2',
            "Passwörter stimmen nicht überein.",
            notification="Passwörter stimmen nicht überein.",
        )
        f = self.response.forms['passwordresetform']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)
        # Second reset with same link should fail
        self.get(link)
        self.assertTitle("Passwort zurücksetzen")
        self.assertPresence(
            "Link ist ungültig oder wurde bereits verwendet.", div="notifications"
        )

    @prepsql("DELETE FROM core.email_states")
    def test_password_reset_username_change(self) -> None:
        user = USER_DICT['berta']
        username = user['username']
        self.get("/")
        self.traverse("Passwort zurücksetzen")
        f = self.response.forms['passwordresetform']
        f['email'] = username
        self.submit(f)
        link = self.fetch_link()
        cookie = self.core.make_reset_cookie(
            self.key, user["id"], datetime.timedelta(seconds=10)
        )
        with self.switch_user('vera'):
            self.core.change_username(
                self.key, user['id'], "new_username@example.cde", password=None
            )
        self.get(link)
        self.assertPresence(
            "Link ist ungültig oder wurde bereits verwendet.", div="notifications"
        )
        with self.assertRaises(ParameterInvalidError):
            self.core.check_reset_cookie(self.key, persona_id=user["id"], cookie=cookie)

    def test_admin_reset_password(self) -> None:
        new_password = "krce63koLe#$e"
        self.setUp()
        user = USER_DICT['vera']
        self.login(user)
        self.admin_view_profile('ferdinand')
        f = self.response.forms['sendpasswordresetform']
        self.submit(f)
        link = self.fetch_link()
        self.logout()
        self.get(link)
        self.assertTitle("Neues Passwort setzen")
        f = self.response.forms['passwordresetform']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)
        other = USER_DICT['ferdinand']
        self.login(other)
        self.assertIn('loginform', self.response.forms)
        new_other = dict(other)
        new_other['password'] = new_password
        self.login(new_other)
        self.assertNotIn('loginform', self.response.forms)
        self.assertLogin(other['given_names'])

    @as_users("vera", "ferdinand")
    def test_cde_admin_reset_password(self) -> None:
        self.realm_admin_view_profile('berta', 'cde')
        self.assertTitle("Bertå Beispiel")
        f = self.response.forms['sendpasswordresetform']
        self.submit(f)
        self.assertPresence("E-Mail abgeschickt.", div='notifications')
        self.assertTitle("Bertå Beispiel")

    @as_users("ferdinand", "nina")
    def test_ml_admin_reset_password(self) -> None:
        self.realm_admin_view_profile('janis', 'ml')
        self.assertTitle("Janis Jalapeño")
        f = self.response.forms['sendpasswordresetform']
        self.submit(f)
        self.assertPresence("E-Mail abgeschickt.", div='notifications')
        self.assertTitle("Janis Jalapeño")

    @as_users("vera", "berta", "emilia")
    def test_change_username(self) -> None:
        # First test with current username
        user = self.user
        current_username = self.user['username']
        self.traverse(
            {'description': self.user['given_names']},
            {'href': '/core/self/username/change'},
        )
        f = self.response.forms['usernamechangeform']
        f['new_username'] = current_username
        self.submit(f, check_notification=False)
        self.assertValidationError(
            "new_username", "Muss sich von der aktuellen E-Mail-Adresse unterscheiden."
        )
        self.assertNonPresence("E-Mail abgeschickt!", div="notifications")
        # Now with taken username
        f['new_username'] = "charly@example.cde"
        self.submit(f, check_notification=False)
        self.assertValidationError("new_username", "E-Mail-Adresse bereits vorhanden.")
        # Now with new username
        new_username = "zelda@example.cde"
        f = self.response.forms['usernamechangeform']
        f['new_username'] = new_username
        self.submit(f)
        link = self.fetch_link()
        self.get(link)
        f = self.response.forms['usernamechangeform']
        f['password'] = self.user['password']
        self.submit(f)
        if self.user_in("vera"):
            # There will be two mails in this case.
            text = self.fetch_mail_content(0)
            self.assertIn("E-Mail-Adresse des Admins Vera Verwaltung", text)
        else:
            # In this case, there will only one mail (to the old address)
            # TODO Actually test that
            with self.assertRaises(IndexError):
                self.fetch_mail_content(1)
        self.logout()
        self.assertIn('loginform', self.response.forms)
        self.login(self.user)
        self.assertIn('loginform', self.response.forms)
        new_user = dict(user)
        new_user['username'] = new_username
        self.login(new_user)
        self.assertNotIn('loginform', self.response.forms)
        self.assertLogin(self.user['given_names'])

    def test_admin_username_change(self) -> None:
        vera = USER_DICT['vera']
        self.get('/')
        for user_id in ['berta', 'anton']:
            self.login(vera)
            self.admin_view_profile(user_id)
            self.traverse({'href': '/username/adminchange'})
            f = self.response.forms['usernamechangeform']
            new_username = f"{user_id}lotta@example.cde"
            f['new_username'] = new_username
            self.submit(f)
            if user_id == "anton":
                text = self.fetch_mail_content()
                self.assertIn("E-Mail-Adresse des Admins Anton", text)
            else:
                with self.assertRaises(IndexError):
                    self.fetch_mail_content()
            self.logout()
            user = USER_DICT[user_id]
            self.login(user)
            self.assertIn('loginform', self.response.forms)
            new_user = dict(user)
            new_user['username'] = new_username
            self.login(new_user)
            self.assertNotIn('loginform', self.response.forms)
            self.assertLogin(new_user['given_names'])
            self.logout()

    def test_any_admin_query(self) -> None:
        admin1 = USER_DICT["anton"]
        admin2 = USER_DICT["martin"]
        new_admin1 = USER_DICT["garcia"]
        new_admin2 = USER_DICT["berta"]
        new_privileges1 = Roles.ml_admin
        new_privileges2 = Roles.assembly_admin
        # Grant new admin privileges.
        self._approve_privilege_change(
            admin1, admin2, new_admin1, new_privileges1, old_privileges=Roles.none()
        )
        self.logout()
        self._approve_privilege_change(
            admin1, admin2, new_admin2, new_privileges2, old_privileges=Roles.none()
        )
        self.logout()
        # Check results of Any Admin query.
        self.login(admin1)
        self.get('/core/search/user')
        self.traverse("Alle Admins")
        self.assertPresence("Ergebnis [17]", div='query-results')
        self.assertPresence("Akira", div='query-result')
        self.assertPresence("Anton", div='query-result')
        self.assertPresence("Annika", div='query-result')
        self.assertPresence("Beispiel", div='query-result')
        self.assertPresence("Quintus", div='query-result')
        self.assertPresence("Farin", div='query-result')
        self.assertPresence("Findus", div='query-result')
        self.assertPresence("Generalis", div='query-result')
        self.assertPresence("Katarina", div='query-result')
        self.assertPresence("Ludwig", div='query-result')
        self.assertPresence("Meister", div='query-result')
        self.assertPresence("Neubauer", div='query-result')
        self.assertPresence("Olafson", div='query-result')
        self.assertPresence("Panther", div='query-result')
        self.assertPresence("Viktor", div='query-result')
        self.assertPresence("Vera", div='query-result')

    @prepsql("DELETE FROM core.email_states")
    def test_privilege_change(self) -> None:
        # Grant new admin privileges.
        new_admin = USER_DICT["berta"]
        new_privileges = Roles.event_admin | Roles.assembly_admin | Roles.cdelokal_admin
        new_password = "ihsokdmfsod"
        new_admin_copy = self._approve_privilege_change(
            USER_DICT["martin"],
            USER_DICT["anton"],
            new_admin,
            new_privileges,
            old_privileges=Roles.none(),
            new_password=new_password,
        )
        user_mail = self.fetch_mail_content(0)
        self.assertIn(
            "Deine Adminrechte in der CdE-Datenbank haben sich geändert.", user_mail
        )
        admins_mail = self.fetch_mail_content(1)
        self.assertIn("folgende Adminprivilegien hinzugefügt:", admins_mail)
        self.assertIn("Veranstaltungs-Admin", admins_mail)
        self.assertIn("Versammlungs-Admin", admins_mail)
        self.assertIn("CdElokal-Admin", admins_mail)
        # Check success.
        f = self.response.forms["quickpersonasearch"]
        f["phrase"] = new_admin["DB-ID"]
        self.submit(f)
        for role in new_privileges:
            self.assertPresence(self.gettext(str(role)), div="admin-realms")
        self.logout()

        # Check privilege form for user with fewer realms.
        new_admin2 = get_user("emilia")
        self._approve_privilege_change(
            get_user("martin"),
            get_user("anton"),
            new_admin2,
            Roles.event_admin | Roles.complaint_admin,
            Roles.none(),
        )
        self.logout()
        self._approve_privilege_change(
            get_user("martin"),
            get_user("anton"),
            new_admin2,
            Roles.event_admin,
            Roles.event_admin | Roles.complaint_admin,
        )

        # Check that we can login with new credentials but not with old.
        self.logout()
        self.login(new_admin)
        self.assertPresence("Login fehlgeschlagen.", div="notifications")
        self.login(new_admin_copy)
        self.assertNonPresence("Login fehlgeschlagen.", div="notifications")
        self.assertLogin(new_admin['given_names'])

    @as_users("anton")
    def test_change_privileges_dependency_error(self) -> None:
        new_admin = USER_DICT["berta"]
        self.get(f"/core/persona/{new_admin["id"]}/privileges")
        self.assertTitle(f"Privilegien ändern für {new_admin["default_name_format"]}")
        f = self.response.forms['privilegechangeform']
        f["roles"] = [Roles.finance_admin]
        f["notes"] = "Berta ist jetzt Praktikant der Finanzvorstände."
        self.submit(f, check_notification=False)
        self.assertValidationError(
            "roles",
            "Diese Rolle kann nicht an nicht-CdE-Admin vergeben werden.",
            index=list(Roles.all_admin_roles()).index(Roles.finance_admin),
        )
        f["roles"] = [Roles.cde_admin, Roles.finance_admin]
        f["notes"] = "Dann ist Berta jetzt eben CdE- und Finanz-Admin."
        self.submit(f)

    def test_privilege_change_reject(self) -> None:
        # Grant new admin privileges.
        new_admin = USER_DICT["berta"]
        new_privileges = Roles.event_admin | Roles.assembly_admin
        self._reject_privilege_change(
            USER_DICT["anton"],
            USER_DICT["martin"],
            new_admin,
            new_privileges,
            old_privileges=Roles.none(),
        )
        self.assertNonPresence("E-Mail")
        # Check success.

        f = self.response.forms["quickpersonasearch"]
        f["phrase"] = new_admin["DB-ID"]
        self.submit(f)
        for role in new_privileges:
            self.assertNonPresence(self.gettext(str(role)), div="admin-realms")

    @as_users("anton")
    def test_privilege_change_realm_restrictions(self) -> None:
        new_admin = USER_DICT["emilia"]
        f = self.response.forms['adminshowuserform']
        f['phrase'] = new_admin["DB-ID"]
        self.submit(f)
        self.traverse({'href': '/core/persona/{}/privileges'.format(new_admin["id"])})
        self.assertTitle(
            "Privilegien ändern für {}".format(new_admin["default_name_format"])
        )
        f = self.response.forms['privilegechangeform']
        self.assertNotIn('is_meta_admin', f.fields)
        self.assertNotIn('is_core_admin', f.fields)
        self.assertNotIn('is_cde_admin', f.fields)
        self.assertNotIn('is_finance_admin', f.fields)

    @as_users("anton", "vera")
    def test_invalidate_password(self) -> None:
        other_user_name = "berta"
        self.admin_view_profile(other_user_name)
        f = self.response.forms["invalidatepasswordform"]
        f["confirm_username"] = "something else"
        self.submit(f, check_notification=False)
        self.assertValidationError(
            'confirm_username', "Bitte gib die Emailadresse des Accounts an."
        )
        f["confirm_username"] = USER_DICT[other_user_name]["username"]
        self.submit(f)
        self.logout()
        self.login(USER_DICT[other_user_name])
        self.assertPresence("Login fehlgeschlagen.", div="notifications")

    @prepsql(
        "DELETE FROM core.email_states;"
        " UPDATE event.events SET is_archived = True WHERE id = 3"
    )
    def test_archival_admin_requirement(self) -> None:
        # First grant admin privileges to new admin.
        new_admin = USER_DICT["berta"]
        new_privileges = Roles.core_admin | Roles.cde_admin
        new_password = "ponsdfsidnsdgj"
        new_admin_copy = self._approve_privilege_change(
            USER_DICT["anton"],
            USER_DICT["martin"],
            new_admin,
            new_privileges,
            old_privileges=Roles.none(),
            new_password=new_password,
        )
        # Test archival
        self.logout()
        self.login(new_admin_copy)
        self.admin_view_profile("daniel")
        f = self.response.forms["archivepersonaform"]
        f["note"] = "Archived for testing."
        f["ack_delete"].checked = True
        self.submit(f)
        self.assertPresence("Der Account ist archiviert.", div='archived')

    def test_privilege_change_self_approval(self) -> None:
        user = get_user("anton")
        with self.switch_user(user):
            current_roles = (
                self.core.get_persona_status(self.key, user["id"]).get_user_roles()
                & Roles.all_admin_roles()
            )
        new_privileges = current_roles - Roles.event_admin
        self._initialize_privilege_change(
            user, user, user, new_privileges, current_roles
        )
        self.login(user)
        self.traverse("Admin-Änderungen", "Anton Administrator")
        self.assertPresence(
            "Diese Änderung der Admin-Privilegien wurde von Dir angestoßen",
            div="notifications",
        )
        self.assertNotIn('ackprivilegechangeform', self.response.forms)

    @as_users("anton")
    def test_meta_admin_archival(self) -> None:
        self.admin_view_profile("martin")
        f = self.response.forms["archivepersonaform"]
        f["note"] = "Archived for testing."
        f["ack_delete"].checked = True
        self.submit(f, check_notification=False)
        self.assertPresence(
            "Admins können nicht archiviert werden.", div="notifications"
        )
        self.assertNonPresence("Account ist archiviert", div="notifications")
        self.assertPresence(USER_DICT["martin"]["username"])

    def _initialize_privilege_change(
        self,
        admin1: UserIdentifier,
        admin2: UserIdentifier,
        new_admin: UserObject,
        new_privileges: RoleSet | Roles,
        old_privileges: RoleSet | Roles | None = None,
        note: str = "For testing.",
    ) -> None:
        """Helper to initialize a privilege change."""
        self.login(admin1)
        f = self.response.forms["quickpersonasearch"]
        f["phrase"] = new_admin["DB-ID"]
        self.submit(f)
        self.traverse({"href": f"/core/persona/{new_admin["id"]}/privileges"})
        self.assertTitle(f"Privilegien ändern für {new_admin["default_name_format"]}")
        f = self.response.forms["privilegechangeform"]
        if old_privileges is not None:
            if isinstance(old_privileges, Roles):
                old_privileges = RoleSet([old_privileges])  # pragma: no cover
            admin_roles = Roles.all_admin_roles()
            persona_roles = self.core.get_roles_single(self.key, new_admin["id"])
            available_admin_roles = [
                admin_role
                for admin_role in admin_roles
                if persona_roles.has(admin_role.required_roles)
                or admin_roles.has(admin_role.required_roles)
            ]
            if old_privileges not in RoleSet(available_admin_roles):
                self.fail(
                    f"Invalid old privileges '{old_privileges}', available: '{RoleSet(available_admin_roles)}'"
                )
            for i, admin_role in enumerate(available_admin_roles):
                checkbox = f.get("roles", index=i)
                self.assertEqual(str(admin_role), checkbox._value)
                self.assertEqual(
                    admin_role in old_privileges, checkbox.checked, admin_role
                )
        f["roles"] = (
            list(new_privileges)
            if isinstance(new_privileges, RoleSet)
            else [new_privileges]
        )
        f["notes"] = note
        self.submit(f)
        self.logout()

    def _approve_privilege_change(
        self,
        admin1: UserIdentifier,
        admin2: UserIdentifier,
        new_admin: UserObject,
        new_privileges: RoleSet | Roles,
        old_privileges: RoleSet | Roles | None = None,
        note: str = "For testing.",
        new_password: str | None = None,
    ) -> UserObject:
        """Helper to make a user an admin."""
        self._initialize_privilege_change(
            admin1, admin2, new_admin, new_privileges, old_privileges, note
        )
        # Confirm privilege change.
        self.login(admin2)
        self.traverse(
            {'description': "Admin-Änderungen"},
            {'description': new_admin['family_name']},
        )
        f = self.response.forms["ackprivilegechangeform"]
        self.submit(f)
        self.assertNotification("Änderung wurde übernommen.", 'success')
        if new_password:
            saved = self.response
            mail = self.fetch_mail_content()
            self.assertIn("Passwort", mail)
            link = self.fetch_link(num=2)
            self.get(link)
            f = self.response.forms["passwordresetform"]
            f["new_password"] = new_password
            f["new_password2"] = new_password
            self.submit(f)
            # Only do this with a deepcopy of the user!
            new_admin = dict(new_admin)
            new_admin['password'] = new_password
            self.response = saved
        return new_admin

    def _reject_privilege_change(
        self,
        admin1: UserIdentifier,
        admin2: UserIdentifier,
        new_admin: UserObject,
        new_privileges: RoleSet | Roles,
        old_privileges: RoleSet | Roles | None = None,
        note: str = "For testing.",
    ) -> None:
        """Helper to reject a privilege change."""
        self._initialize_privilege_change(
            admin1, admin2, new_admin, new_privileges, old_privileges, note
        )
        # Confirm privilege change.
        self.login(admin2)
        self.traverse(
            {'description': "Admin-Änderungen"},
            {'description': new_admin['family_name']},
        )
        f = self.response.forms["nackprivilegechangeform"]
        self.submit(f)
        self.assertPresence("Änderung abgelehnt.", div="notifications")

    @as_users("vera")
    def test_resend_welcome_mail(self) -> None:
        # cde realm, but no member
        self.admin_view_profile("werner")
        f = self.response.forms["resendwelcomemailform"]
        self.submit(f)
        mailtext = self.fetch_mail_content()
        self.assertIn("vor kurzem ein Aufnahmeangebot in den Club", mailtext)

        # member
        self.admin_view_profile("inga")
        f = self.response.forms["resendwelcomemailform"]
        self.submit(f)
        mailtext = self.fetch_mail_content()
        self.assertIn("Ein herzliches Willkommen im Club der Ehemaligen", mailtext)

    @as_users("vera")
    def test_toggle_activity(self) -> None:
        for i, u in enumerate((
            "berta",
            "charly",
            "daniel",
            "emilia",
            "garcia",
            "inga",
            "janis",
            "kalif",
            "martin",
            "olaf",
        )):
            with self.subTest(target=u):
                self.admin_view_profile(u)
                f = self.response.forms['activitytoggleform']
                self.submit(f)
                msg = "Account ist deaktiviert."
                if u in {"olaf"}:
                    self.assertNonPresence(msg)
                    self.assertPresence("Ja", div='account-active')
                else:
                    self.assertPresence(msg, div='deactivated')
                    self.assertPresence("Nein", div='account-active')
                f = self.response.forms['activitytoggleform']
                self.submit(f)
                if u in {"olaf"}:
                    self.assertPresence(msg, div='deactivated')
                    self.assertPresence("Nein", div='account-active')
                else:
                    self.assertNonPresence(msg)
                    self.assertPresence("Ja", div='account-active')

    @storage
    @as_users("vera", "berta", maintain_data=True)
    def test_get_foto(self) -> None:
        response = self.app.get(
            '/core/foto/e83e5a2d36462d6810108d6a5fb556dcc6ae210a580bfe4f6211fe925e6'
            '1ffbec03e425a3c06bea24333cc17797fc29b047c437ef5beb33ac0f570c6589d64f9'
        )
        self.assertTrue(response.body.startswith(b"\x89PNG"))
        self.assertTrue(len(response.body) > 10000)

    @storage
    @as_users("vera", "berta")
    def test_set_foto(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'description': 'Profilbild ändern'},
        )
        f = self.response.forms['setfotoform']
        self.submit(f, check_notification=False)
        self.assertValidationError('foto', "Darf nicht leer sein.")
        with open(self.testfile_dir / "picture.png", 'rb') as datafile:
            data = datafile.read()
        my_hash = get_hash(data)
        f['foto'] = webtest.Upload("picture.png", data, "application/octet-stream")
        self.submit(f)
        self.assertIn(f'foto/{my_hash}', self.response.text)
        self.get(f'/core/foto/{my_hash}')
        self.assertEqual(data, self.response.body)

    @storage
    @as_users("vera", "berta")
    def test_set_foto_jpg(self) -> None:
        self.traverse(
            {'description': self.user['given_names']},
            {'description': 'Profilbild ändern'},
        )
        f = self.response.forms['setfotoform']
        with open(self.testfile_dir / "picture.jpg", 'rb') as datafile:
            data = datafile.read()
        my_hash = get_hash(data)
        f['foto'] = webtest.Upload("picture.jpg", data, "application/octet-stream")
        self.submit(f)
        self.assertIn(f'foto/{my_hash}', self.response.text)
        self.get(f'/core/foto/{my_hash}')
        self.assertEqual(data, self.response.body)

    @as_users("berta")
    def test_reset_foto(self) -> None:
        self.traverse({'description': self.user['given_names']})
        foto_hash = self.get_sample_datum('core.personas', self.user['id'])['foto']
        self.assertIn(f'foto/{foto_hash}', self.response.text)
        self.traverse({'description': 'Profilbild ändern'})
        f = self.response.forms['resetfotoform']
        self.submit(f, check_notification=False)
        self.assertPresence("Profilbild entfernt.", div="notifications")
        self.assertNotIn(f'foto/{foto_hash}', self.response.text)

    @as_users("vera")
    def test_user_search(self) -> None:
        self.traverse({'description': 'Accounts verwalten'})
        self.assertTitle("Allgemeine Accountverwaltung")
        f = self.response.forms['queryform']
        f['qop_username'] = QueryOperators.match.value
        f['qval_username'] = 'n'
        for field in f.fields:
            if field and field.startswith('qsel_'):
                f[field].checked = True
        self.submit(f)
        self.assertTitle("Allgemeine Accountverwaltung")
        self.assertPresence("Ergebnis [15]", div='query-results')
        self.assertPresence("Jalapeño", div='query-result')

    @as_users("vera")
    def test_create_user(self) -> None:

        def _traverse_to_realm(realm: str | None = None) -> webtest.Form:
            self.traverse('Index', 'Accounts verwalten', 'Account anlegen')
            self.assertTitle("Account anlegen")
            f = self.response.forms['selectrealmform']
            if realm:
                f['realm'] = realm
            return f

        self.submit(_traverse_to_realm('cde'))
        self.assertTitle("Neues Mitglied anlegen")
        self.submit(_traverse_to_realm('event'))
        self.assertTitle("Neuen Veranstaltungsaccount anlegen")
        self.submit(_traverse_to_realm('assembly'))
        self.assertTitle("Neuen Versammlungsaccount anlegen")
        self.submit(_traverse_to_realm('ml'))
        self.assertTitle("Neuen Mailinglistenaccount anlegen ")
        # There is no kind "Core user"
        f = _traverse_to_realm()
        f['realm'].force_value('core')
        self.submit(f, check_notification=False)
        self.assertValidationError('realm', "Kein gültiger Bereich.")

    @as_users("vera")
    def test_archived_user_search(self) -> None:
        self.traverse("Accounts verwalten")
        self.assertTitle("Allgemeine Accountverwaltung")
        f = self.response.forms['queryform']
        f['qop_is_archived'] = QueryOperators.equal.value
        f['qval_is_archived'] = True
        self.submit(f)
        self.assertPresence("Ergebnis [2]", div='query-results')
        self.assertNonPresence("Anton", div='query-result')
        self.assertPresence("Hell", div='query-result')
        self.assertPresence("Lost", div='query-result')
        self.assertNonPresence("N/A", div='query-result')

        f['qop_is_archived'] = ""
        f['qval_is_archived'] = ""
        self.submit(f)
        self.assertPresence("Ergebnis [28]", div='query-results')
        self.assertPresence("Anton", div='query-result')

        f['qop_given_names'] = QueryOperators.match.value
        f['qval_given_names'] = 'des'
        for field in f.fields:
            if field and field.startswith('qsel_'):
                f[field].checked = True
        self.submit(f)
        self.assertTitle("Allgemeine Accountverwaltung")
        self.assertPresence("Ergebnis [1]", div='query-results')
        self.assertPresence("Hell", div='query-result')

    @as_users("vera")
    def test_show_archived_user(self) -> None:
        self.admin_view_profile('hades', check=False)
        self.assertTitle("Hades Hell")
        self.assertPresence("Der Account ist archiviert.", div='archived')

    @as_users("paul", "quintus")
    def test_archive_user(self) -> None:
        if self.user_in("paul"):
            self.admin_view_profile('charly')
        else:
            self.realm_admin_view_profile('charly', realm='cde')
        self.assertTitle("Charly Clown")
        self.assertNonPresence("Der Account ist archiviert.")
        self.assertPresence("Zirkusstadt", div='address')
        f = self.response.forms['archivepersonaform']
        f['ack_delete'].checked = True
        self.submit(f, check_notification=False, check_mandatory_filled=False)
        self.assertValidationError("note", "Darf nicht leer sein")
        self.assertTitle("Charly Clown")
        self.assertNonPresence("Der Account ist archiviert.")
        self.assertPresence("Zirkusstadt", div='address')
        f = self.response.forms['archivepersonaform']
        f['ack_delete'].checked = False
        f['note'] = "Archived for testing."
        self.submit(f, check_notification=False)
        f = self.response.forms['archivepersonaform']
        f['ack_delete'].checked = True
        self.submit(f)
        self.assertTitle("Charly Clown")
        self.assertPresence("Der Account ist archiviert.", div='archived')
        self.assertNonPresence("Zirkusstadt")
        saved_response = self.response
        self.traverse("Veranstaltungs-Daten")
        self.response = saved_response
        self.traverse({'description': "Account wiederherstellen"})
        f = self.response.forms['dearchivepersonaform']
        f['new_username'] = "charly@example.cde"
        self.submit(f)
        self.assertTitle("Charly Clown")
        self.assertNonPresence("Der Account ist archiviert.")

    @as_users("vera")
    def test_purge_user(self) -> None:
        self.admin_view_profile('hades', check=False)
        self.assertTitle("Hades Hell")
        self.assertPresence("Der Account ist archiviert.", div='archived')
        f = self.response.forms['purgepersonaform']
        self.submit(f, check_notification=False)
        f = self.response.forms['purgepersonaform']
        f['ack_delete'].checked = True
        self.submit(f)
        self.assertTitle("N. N.")
        self.assertNonPresence("Hades")
        self.assertPresence(
            "Name N. N."
            " Geburtsdatum N/A Geschlecht keine Angabe"
            " Pronomen – Pronomen auf Namensschild Nein",
            div='personal-information',
            exact=True,
        )
        self.assertNonPresence("archiviert")
        self.assertPresence("Der Account wurde geleert.", div='purged')
        self.assertNotIn('dearchivepersonaform', self.response.forms)
        self.assertNotIn('purgepersonaform', self.response.forms)

    @as_users("farin")
    def test_modify_balance(self) -> None:
        self.admin_view_profile('ferdinand')
        self.assertPresence("22,20 €", div='balance')
        self.assertNonPresence("Probemitgliedschaft")
        self.traverse({'description': 'Guthaben anpassen'})
        self.assertTitle("Guthaben anpassen für Ferdinand Findus")
        # Test form default values
        f = self.response.forms['modifybalanceform']
        self.assertEqual(f['new_balance'].value, "22.20")
        f['change_note'] = 'nop'
        # Test 'Nothing changed!' info
        self.submit(f, check_notification=False)
        self.assertPresence("Keine Änderungen", div="notifications")
        self.assertTitle("Guthaben anpassen für Ferdinand Findus")
        # Test missing change note entry warning
        f = self.response.forms['modifybalanceform']
        f['new_balance'] = 15.66
        self.submit(f, check_notification=False, check_mandatory_filled=False)
        self.assertTitle("Guthaben anpassen für Ferdinand Findus")
        self.assertValidationError("change_note", "Darf nicht leer sein.")
        # Test changing balance
        f = self.response.forms['modifybalanceform']
        f['new_balance'] = 15.66
        f['change_note'] = 'deduct stolen cookies'
        self.submit(f)
        self.assertPresence("15,66 €", div='balance')

    @as_users("vera")
    def test_meta_info(self) -> None:
        self.traverse("Mitglieder")
        self.assertPresence("Sozialbank", div="payment-info")
        self.assertPresence(
            iban_filter(Accounts.Sozialbank.get_iban()), div="payment-info"
        )
        self.assertNonPresence("Skatbank", div="payment-info")
        self.traverse("Index", "Metadaten")
        self.assertTitle("Metadaten")
        f = self.response.forms['changeinfoform']
        self.assertEqual("Bertålotta Beispiel", f["Finanzvorstand_Name"].value)
        f["Finanzvorstand_Name"] = "Zelda"
        f["membership_fee_account"] = ""
        self.submit(f, check_notification=False)
        self.assertValidationError("membership_fee_account", "Ungültige Eingabe")
        f["membership_fee_account"] = Accounts.Skatbank
        self.submit(f)
        self.assertTitle("Metadaten")
        f = self.response.forms['changeinfoform']
        self.assertEqual("Zelda", f["Finanzvorstand_Name"].value)
        self.traverse("Mitglieder")
        self.assertNonPresence("Sozialbank", div="payment-info")
        self.assertPresence("Skatbank", div="payment-info")
        self.assertPresence(
            iban_filter(Accounts.Skatbank.get_iban()), div="payment-info"
        )

    def test_lockdown_web(self) -> None:
        self.login('vera')
        self.traverse("Metadaten")
        f = self.response.forms['changeinfoform']
        f['lockdown_web'].checked = True
        self.submit(f)
        self.assertNotification("nur, wenn du weißt, warum", 'warning')
        self.traverse("Index", "Accounts verwalten")  # test that admins can access
        self.logout()
        self.assertNotification("Wartungsarbeiten", 'info')
        self.assertNotification("leider nicht verfügbar", 'info')
        self.login('inga')  # forbidden
        self.assertNonPresence("Inga", div='navbar-collapse-1')
        self.login('annika')  # forbidden
        self.assertNonPresence("Annika", div='navbar-collapse-1')
        self.login('martin')  # meta admin, login allowed
        self.assertPresence("Martin", div='navbar-collapse-1')
        self.assertNotification("nur, wenn du weißt, warum", 'warning')
        self.logout()
        self.login('paul')
        self.traverse("Metadaten")
        f = self.response.forms['changeinfoform']
        self.assertTrue(f['lockdown_web'].checked)
        f['lockdown_web'].checked = False
        self.assertNonPresence("Wartungsarbeiten")

    @as_users("berta")
    def test_changelog(self) -> None:
        # Test warnings about name ambiguity.
        self.traverse("Meine Daten", "Bearbeiten")
        f = self.response.forms['changedataform']
        f['family_name'] = f['birth_name'] = f['name_supplement'] = "Ganondorf"
        f['legal_given_names'] = f['nickname'] = f['given_names'].value
        self.submit(f, check_notification=False)
        self.assertValidationWarning(
            'birth_name', "Geburtsname entspricht dem Familiennamen"
        )
        self.assertValidationWarning(
            'legal_given_names', "Bürgerlicher Vorname entspricht dem Rufnamen"
        )
        self.assertValidationWarning('nickname', "Spitzname entspricht dem Rufnamen")
        self.assertValidationWarning(
            'name_supplement', "Sollte nicht deinen Namen enthalten"
        )

        # Test regular changelog facility.
        self.traverse("Meine Daten", "Bearbeiten")
        f = self.response.forms['changedataform']
        f['family_name'] = "Ganondorf"
        f['birth_name'] = ""
        self.submit(f, check_notification=False)
        self.assertPresence("Die Änderung wartet auf Bestätigung.", div='notifications')
        self.assertPresence(self.user['family_name'], div='personal-information')
        self.assertPresence("Gemeinser", div='personal-information')
        self.assertNonPresence('Ganondorf')
        with self.switch_user("annika"):
            # event admin may not see cde user change
            self.traverse({'description': 'Änderungen prüfen'})
            self.assertTitle("Zu prüfende Profiländerungen [0]")
            self.get('/core/persona/2/changelog/inspect', status=403)
        with self.switch_user("ferdinand"):
            # event+cde admin can see everything
            self.traverse({'description': 'Änderungen prüfen'})
            self.assertTitle("Zu prüfende Profiländerungen [1]")
        with self.switch_user("vera"):
            self.traverse({'description': 'Änderungen prüfen'})
            self.assertTitle("Zu prüfende Profiländerungen [1]")
            self.traverse('Bertå Beispiel', 'Änderungen bearbeiten')
            self.assertTitle("Bertå Beispiel bearbeiten")
            f = self.response.forms["changedataform"]
            self.assertEqual("Ganondorf", f["family_name"].value)
            self.traverse('Änderungen prüfen', 'Bertå Beispiel')
            f = self.response.forms['ackchangeform']
            self.submit(f)
            self.assertTitle("Zu prüfende Profiländerungen [0]")
            self.traverse({'description': 'Änderungs-Log'})
            f = self.response.forms['logshowform']
            f['reviewed_by'] = 'DB-22-1'
            self.submit(f)
            self.assertTitle('Änderungs-Log [1–1 von 1]')
            self.assertPresence("Bertå Ganondorf")
        self.traverse(self.user['given_names'])
        self.assertNonPresence(self.user['family_name'])
        self.assertNonPresence("Gemeinser")
        self.assertPresence('Ganondorf', div='personal-information')

        self.traverse("Meine Daten", "Bearbeiten")
        f = self.response.forms['changedataform']
        self.assertEqual(str(const.Genders.female), f['gender'].value)
        f['gender'] = const.Genders.not_specified
        self.submit(f, check_notification=False)
        self.assertValidationError('gender', "Darf nicht leer sein.")
        f['gender'] = const.Genders.male
        self.submit(f, check_notification=False)
        self.assertPresence("Änderung wartet auf Bestätigung", div="notifications")
        with self.switch_user("vera"):
            self.admin_view_profile("berta", check=False)
            self.assertPresence("Geschlecht weiblich")
            self.traverse("Änderungen prüfen", "Ganondorf")
            self.assertPresence("Geschlecht weiblich männlich", div="diff-view")
            f = self.response.forms['ackchangeform']
            self.submit(f)
            self.admin_view_profile("berta", check=False)
            self.assertPresence("Geschlecht männlich")

    @as_users("quintus")
    def test_changelog_review(self) -> None:

        def _berta_change_profile() -> None:
            with self.switch_user("berta"):
                self.traverse("Meine Daten", "Bearbeiten")
                f = self.response.forms['changedataform']
                f['family_name'] = "Ganondorf"
                self.submit(f, check_notification=False)
                self.assertPresence(
                    "Die Änderung wartet auf Bestätigung.", div='notifications'
                )
                self.assertPresence(
                    self.user['family_name'], div='personal-information'
                )
                self.assertPresence("Gemeinser", div='personal-information')
                self.assertNonPresence('Ganondorf')

        def _quintus_displace_change(family_name: str) -> None:
            self.traverse({'description': 'Änderungen prüfen'})
            self.assertTitle("Zu prüfende Profiländerungen [1]")
            self.traverse('Bertå Beispiel', 'Änderungen bearbeiten')
            self.assertTitle("Bertå Beispiel bearbeiten")
            self.assertPresence("Speichern (inklusive zu prüfender Änderungen)")
            f = self.response.forms['changedataform']
            f['family_name'] = family_name
            self.submit(f)

        def _reset() -> None:
            self.realm_admin_view_profile("berta", 'cde', check=False)
            self.traverse("Bearbeiten")
            f = self.response.forms['changedataform']
            f['family_name'] = "Beispiel"
            self.submit(f)
            self.assertTitle("Bertå Beispiel")

        with self.switch_user("paul"):
            total_entries = self.core.retrieve_changelog_meta(
                self.key, ChangelogLogFilter()
            )[0]

        _berta_change_profile()
        _quintus_displace_change("Beispiel")
        self.assertTitle("Bertå Beispiel")
        self.assertNotification(
            "Änderung hat eine ausstehende Änderung zurückgesetzt.", 'warning'
        )
        self.assertPresence("Beispiel")
        self.assertNonPresence("Ganon")
        self.assertNonPresence("dorf")

        _berta_change_profile()
        _quintus_displace_change("Ganon")
        self.assertTitle("Bertå Ganon")
        self.assertNonPresence("Beispiel", div='personal-information')
        self.assertNonPresence("dorf")

        _reset()
        _berta_change_profile()
        with self.switch_user("berta"):
            # Second edit: Change information which requires no review
            self.traverse("Meine Daten", "Bearbeiten")
            f = self.response.forms['changedataform']
            f['affiliation'] = "Jederfrau"
            self.submit(f, check_notification=False)
            self.assertPresence(
                "Die Änderung wartet auf Bestätigung.", div='notifications'
            )
            self.assertPresence(self.user['family_name'], div='personal-information')
            self.assertPresence("Jedermann", div='additional')
            self.assertNonPresence("Jederfrau")
            self.assertNonPresence('Ganondorf')
            # Third edit: Reset information which require review
            self.traverse("Bearbeiten")
            f = self.response.forms['changedataform']
            f['family_name'] = "Beispiel"
            self.submit(f)
            # Result: No review necessary
            self.assertPresence("Beispiel", div='personal-information')
            self.assertNonPresence("Jedermann")
            self.assertPresence("Jederfrau", div='additional')

        self.traverse({'description': 'Änderungen prüfen'})
        self.assertTitle("Zu prüfende Profiländerungen [0]")
        _berta_change_profile()
        _quintus_displace_change("Ganondorf")
        self.assertTitle("Bertå Ganondorf")
        self.assertNonPresence("Beispiel", div='personal-information')
        self.traverse({'description': 'Änderungen prüfen'})
        self.assertTitle("Zu prüfende Profiländerungen [0]")

        # Check for proper logging
        with self.switch_user("paul"):
            changelog_expectation: tuple[dict[str, int | str | None], ...] = (
                {
                    'code': const.PersonaChangeStati.superseded,
                    'reviewed_by': None,
                    'submitted_by': 2,
                },
                {
                    'code': const.PersonaChangeStati.committed,
                    'reviewed_by': None,
                    'submitted_by': 17,
                },
                {
                    'code': const.PersonaChangeStati.superseded,
                    'reviewed_by': None,
                    'submitted_by': 2,
                },
                {
                    'code': const.PersonaChangeStati.committed,
                    'reviewed_by': None,
                    'submitted_by': 17,
                },
                {
                    'code': const.PersonaChangeStati.committed,
                    'reviewed_by': None,
                    'submitted_by': 17,
                },
                {
                    'code': const.PersonaChangeStati.superseded,
                    'reviewed_by': None,
                    'submitted_by': 2,
                },
                {
                    'code': const.PersonaChangeStati.superseded,
                    'reviewed_by': None,
                    'submitted_by': 2,
                },
                {
                    'code': const.PersonaChangeStati.committed,
                    'reviewed_by': None,
                    'submitted_by': 2,
                },
                {
                    'code': const.PersonaChangeStati.committed,
                    'reviewed_by': 17,
                    'submitted_by': 2,
                },
            )
            i = 2
            for entry in changelog_expectation:
                entry['generation'] = i
                entry['persona_id'] = 2
                entry['automated_change'] = False
                i += 1
                if entry['submitted_by'] == 2:
                    entry['change_note'] = "Normale Änderung."
                else:
                    entry['change_note'] = "Allgemeine Änderung."

            # Set offset to avoid selecting the Init. changelog entries
            self.assertLogEqual(
                changelog_expectation, realm='changelog', offset=total_entries
            )

    @as_users("vera")
    def test_history(self) -> None:
        self.admin_view_profile('berta')
        self.traverse({'href': '/core/persona/2/adminchange'})
        self.assertTitle("Bertå Beispiel bearbeiten")
        f = self.response.forms['changedataform']
        f['nickname'] = "Zelda"
        f['birthday'] = "3.4.1933"
        self.submit(f)
        self.assertPresence("(Zelda)", div='personal-information')
        self.assertTitle("Bertå Beispiel")
        self.assertPresence("03.04.1933", div='personal-information')
        self.traverse({'description': 'Änderungshistorie'})
        self.assertTitle("Änderungshistorie von Bertå Beispiel")
        self.assertPresence(r"Gen 2\W*03.04.1933", regex=True)
        self.assertPresence(r"Gen 1\W*11.02.1981", regex=True)
        self.assertNonPresence("Automatisiert")

        self.admin_view_profile("martin")
        self.traverse({'description': 'Änderungshistorie'})
        self.assertTitle("Änderungshistorie von Martin Meister")
        self.assertPresence("Automatisierte Änderung", div='generation2')
        self.assertNonPresence("Automatisiert", div='generation1')

    @as_users("vera")
    def test_inconsistent_history(self) -> None:
        self.admin_view_profile("lisa")
        self.traverse("Änderungshistorie")
        self.assertPresence("Der Account ist archiviert.", div="static-notifications")
        self.assertPresence("Gen 1", div="is_member-1")
        self.assertPresence("Probemitglied", div="is_member-1")
        self.assertPresence("Aktuell", div="is_member-panic")
        self.assertPresence("Kein Mitglied", div="is_member-panic")

    @as_users("vera")
    def test_markdown(self) -> None:
        self.admin_view_profile('inga')
        self.assertIn('<h4 id="CDEDB_MD_inga">', self.response.text)
        self.assertIn('<div class="toc">', self.response.text)
        self.assertIn(
            '<li><a href="#CDEDB_MD_musik">Musik</a></li>', self.response.text
        )
        self.assertIn(
            '<a class="btn btn-xs btn-warning" href="http://www.cde-ev.de">',
            self.response.text,
        )

    def test_admin_overview(self) -> None:
        # Makes Berta Event + CdE Admin
        new_privileges = Roles.event_admin | Roles.assembly_admin
        self._approve_privilege_change(
            USER_DICT["anton"],
            USER_DICT["martin"],
            USER_DICT["berta"],
            new_privileges,
            old_privileges=Roles.none(),
        )
        self.logout()

        # Check the overview.
        self.login(USER_DICT['inga'])
        self.traverse({"href": "/core/admins"})
        self.assertTitle("Admin-Übersicht")
        self.assertPresence("Anton Administrator", div="meta")
        self.assertPresence("Martin Meiste", div="meta")
        self.assertPresence("Anton Administrator", div="core")
        self.assertNonPresence("Martin Meister", div="core")
        self.assertNonPresence("Bertå Beispiel", div="core")
        self.assertPresence("Anton Administrator", div="cde")
        self.assertPresence("Ferdinand Findus", div="cde")
        self.assertPresence("Anton Administrator", div="finance")
        self.assertPresence("Ferdinand Findus", div="finance")
        self.assertPresence("Anton Administrator", div="event")
        self.assertPresence("Ferdinand Findus", div="event")
        self.assertPresence("Bertå Beispiel", div="event")
        self.assertPresence("Nina Neubauer", div="ml")
        self.assertPresence("Ludwig Lokus", div="cdelokal")
        self.assertPresence("Anton Administrator", div="assembly")
        self.assertPresence("Ferdinand Findus", div="assembly")
        self.assertPresence("Bertå Beispiel", div="assembly")
        self.logout()
        self.login(USER_DICT["janis"])
        self.traverse({'description': 'Admin-Übersicht'})
        self.assertTitle("Admin-Übersicht")
        self.assertPresence("Anton Administrator", div="core")
        self.assertNonPresence("Bertå Beispiel")

    @as_users("vera")
    def test_trivial_promotion(self) -> None:
        self.admin_view_profile('emilia')
        self.traverse({'description': 'Bereich hinzufügen'})
        self.assertTitle("Bereichsänderung für Emilia Eventis")
        f = self.response.forms['realmselectionform']
        self.assertNotIn(Realms.event, f['target_realm'].options)
        f['target_realm'].force_value(Realms.event)
        self.submit(f)
        self.assertPresence("Keine Änderung erforderlich.", div='notifications')
        f['target_realm'] = Realms.cde
        self.submit(f)
        self.assertTitle("Bereichsänderung für Emilia Eventis")
        f = self.response.forms['promotionform']
        self.submit(f, check_notification=False, check_mandatory_filled=False)

        self.assertNotHidden(".pcourse-nojs-info", ".pcourse-noevent-info")
        self.assertHidden(".pcourse-input", ".pcourse-nocourses-info")

        f = self.response.forms['promotionform']
        f['pevent_id'] = 1
        f['is_orga'] = True
        self.assertValidationError('change_note', "Darf nicht leer sein.")
        f['change_note'] = change_note = "Hat eine Akademie organisiert."
        self.submit(f, check_notification=False)

        self.assertNotHidden(".pcourse-input")
        self.assertHidden(
            ".pcourse-nojs-info", ".pcourse-noevent-info", ".pcourse-nocourses-info"
        )

        f['pevent_id'] = 2
        self.submit(f, check_notification=False)

        self.assertNotHidden(".pcourse-nocourses-info")
        self.assertHidden(
            ".pcourse-nojs-info", ".pcourse-noevent-info", ".pcourse-input"
        )

        f = self.response.forms['promotionform']
        self.submit(f, check_notification=False)
        # ignore phone number ValidationWarning
        # TODO list this warnings anywhere?
        # self.assertValidationWarning("mobile", "Telefonnummer scheint invalide zu")
        f[IGNORE_WARNINGS_NAME].checked = True
        self.submit(f)
        self.assertTitle("Emilia Eventis")
        self.assertPresence("0,00 €", div='balance')
        self.assertPresence("Geburtstagsfete Orga", div="past-events")
        self.assertCheckbox(True, "paper_expuls_checkbox")
        self.assertNonPresence("CdE-Mitglied", div="cde-membership")
        self.assertNonPresence("Probemitglied", div="cde-membership")
        self.traverse("Änderungshistorie")
        self.assertPresence(change_note, div="generation2")

        # Do another promotion, this time granting trial membership.
        self.admin_view_profile('nina')
        self.traverse({'description': 'Bereich hinzufügen'})
        self.assertTitle("Bereichsänderung für Nina Neubauer")
        f = self.response.forms['realmselectionform']
        self.assertNotIn("event", f['target_realm'].options)
        f['target_realm'] = Realms.cde
        self.submit(f)
        self.assertTitle("Bereichsänderung für Nina Neubauer")
        f = self.response.forms['promotionform']
        f['pevent_id'] = 1
        f['trial_member'].checked = True
        f['birthday'] = "2000-01-01"
        f['change_note'] = "Per Vorstandsbeschluss aufgenommen."
        self.submit(f, check_notification=False)
        f = self.response.forms['promotionform']
        f['pcourse_id'] = 1
        f['is_instructor'] = True
        self.submit(f)
        self.assertTitle("Nina Neubauer")
        self.assertPresence("0,00 €", div='balance')
        self.assertPresence("Probemitglied", div="cde-membership")
        self.assertPresence("PfingstAkademie", div="past-events")
        self.assertPresence("Swish", div="past-events")
        self.assertPresence("Kursleitung", div="past-events")

        # check for correct welcome mail
        mail = self.fetch_mail_content()
        self.assertIn(USER_DICT['nina']['given_names'], mail)
        self.assertIn("Ein herzliches Willkommen", mail)
        self.assertIn("zum ersten Mal in unserer Datenbank anmeldest", mail)
        self.assertIn("kostenlos", mail)  # check trial membership

    @as_users("vera")
    def test_nontrivial_promotion(self) -> None:
        self.admin_view_profile('kalif')
        self.traverse({'description': 'Bereich hinzufügen'})
        self.assertTitle("Bereichsänderung für Kalif Karabatschi")
        f = self.response.forms['realmselectionform']
        f['target_realm'] = Realms.event
        self.submit(f)
        self.assertTitle("Bereichsänderung für Kalif Karabatschi")
        f = self.response.forms['promotionform']
        # First check error handling by entering an invalid birthday
        f['birthday'] = "foobar"
        self.submit(f, check_notification=False, check_mandatory_filled=False)
        self.assertValidationError("birthday", "Ungültige Eingabe für ein Datum")
        self.assertValidationError('change_note', "Darf nicht leer sein.")
        self.assertTitle("Bereichsänderung für Kalif Karabatschi")
        # Now, do it right
        f['birthday'] = "21.6.1977"
        f['gender'] = const.Genders.female
        f['change_note'] = "Komplizierte Aufnahme"
        self.submit(f)
        self.assertTitle("Kalif Karabatschi")
        self.assertPresence("21.06.1977", div='personal-information')
        # check that no welcome mail is sent - this is for cde promotion only
        with self.assertRaises(IndexError):
            self.fetch_mail_content()

    @as_users("vera")
    def test_ignore_warnings_postal_code(self) -> None:
        self.admin_view_profile("vera")

        self.traverse({'description': 'Bearbeiten \\(normal\\)'})
        f = self.response.forms['changedataform']
        f['postal_code'] = "11111"
        f['address'] = "Hinter der Geheimtür 3"
        f['location'] = "Ganondorfs Versteck"
        self.assertNonPresence("Warnungen ignorieren")
        self.submit(f, check_notification=False)
        self.assertPresence("Ungültige Postleitzahl")
        self.assertPresence("Warnungen ignorieren")
        f = self.response.forms['changedataform']
        f[IGNORE_WARNINGS_NAME].checked = True
        self.submit(f)
        self.assertTitle("Vera Verwaltung")

        self.traverse({'description': 'Bearbeiten \\(mit Adminrechten\\)'})
        f = self.response.forms['changedataform']
        self.assertNonPresence("Warnungen ignorieren")
        self.submit(f, check_notification=False)
        self.assertPresence("Ungültige Postleitzahl")
        self.assertPresence("Warnungen ignorieren")
        f = self.response.forms['changedataform']
        f[IGNORE_WARNINGS_NAME].checked = True
        self.submit(f)
        self.assertNotification("Keine Änderungen.", 'info')

        self.get("/core/genesis/request")
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        self.assertEqual(f['realm'].value, str(Realms.cde))
        f['realm'] = Realms.event
        f['given_names'] = "Zelda"
        f['family_name'] = "Zeruda-Hime"
        f['username'] = "zelda@example.cde"
        f['notes'] = "for testing"
        f['birthday'] = "2000-01-01"
        f['address'] = "Auf dem Hügel"
        # invalid postal code according to validationdata
        f['postal_code'] = "11111"
        f['location'] = "Überall"
        f['country'] = "DE"
        self.assertNonPresence("Warnungen ignorieren")
        self.submit(f, check_notification=False)
        self.assertPresence("Ungültige Postleitzahl")
        self.assertPresence("Warnungen ignorieren")
        f = self.response.forms['genesisform']
        f[IGNORE_WARNINGS_NAME].checked = True
        self.submit(f)
        link = self.fetch_link()
        self.get(link)

        self.traverse('Accountanfragen')
        self.traverse({"href": "/core/genesis/1001/show"})
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        self.traverse('Accountanfrage bearbeiten')
        f = self.response.forms['genesismodifyform']
        self.assertNonPresence("Warnungen ignorieren")
        self.submit(f, check_notification=False)
        self.assertPresence("Ungültige Postleitzahl")
        self.assertPresence("Warnungen ignorieren")
        f = self.response.forms['genesismodifyform']
        f[IGNORE_WARNINGS_NAME].checked = True
        self.submit(f)
        f = self.response.forms['genesisdecisionform']
        self.submit(f, button="decision", value=str(GenesisDecision.approve))

    def _genesis_request(self, data: CdEDBObject, realm: Realms | None = None) -> None:
        if realm:
            self.get('/core/genesis/request?realm=' + str(realm))
        else:
            self.get('/core/genesis/request')
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in data.items():
            f[field] = entry
        if data.get("realm") == Realms.cde:
            with open(self.testfile_dir / "form.pdf", 'rb') as datafile:
                attachment_data = datafile.read()
            f['attachment'] = webtest.Upload(
                "cert.pdf", attachment_data, content_type="application/pdf"
            )
        self.submit(f)
        link = self.fetch_link()
        self.get(link)

    ML_GENESIS_DATA: CdEDBObject = {
        'given_names': "Zelda",
        'family_name': "Zeruda-Hime",
        'username': "zelda@example.cde",
        'notes': "Gimme!",
        'realm': Realms.ml,
    }

    EVENT_GENESIS_DATA = ML_GENESIS_DATA.copy()
    EVENT_GENESIS_DATA.update({
        'realm': Realms.event,
        'gender': const.Genders.other,
        'birthday': "1987-06-05",
        'address': "An der Eiche",
        'postal_code': "12345",
        'location': "Marcuria",
        'country': "AQ",
    })

    CDE_GENESIS_DATA = EVENT_GENESIS_DATA.copy()
    CDE_GENESIS_DATA.update({
        'realm': Realms.cde,
    })

    def test_genesis_legacy_links(self) -> None:
        # ensure we accept old link format on printed flyers and Website without "Realms." prefix
        for realm in ("ml", "event", "cde"):
            self.get(f"/core/genesis/request?realm={realm}")
            self.assertNonPresence("Validierung fehlgeschlagen", div="notifications")
            f = self.response.forms["genesisform"]
            self.assertEqual(f["realm"].value, f"Realms.{realm}")

    def test_genesis_event(self) -> None:
        self._genesis_request(self.EVENT_GENESIS_DATA)

        self.login('vera')

        # modify data
        self.traverse({'description': 'Accountanfrage'})
        self.assertTitle("Accountanfragen")
        self.assertPresence("zelda@example.cde", div='request-1001')
        self.assertNonPresence("zorro@example.cde")
        self.traverse({'href': '/core/genesis/1001/modify'})
        self.assertTitle("Accountanfrage bearbeiten (Zelda Zeruda-Hime)")
        f = self.response.forms['genesismodifyform']
        f['username'] = 'zorro@example.cde'
        self.submit(f)
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        self.assertNonPresence("zelda@example.cde")
        self.assertPresence("zorro@example.cde", div='username')

        # change realm to cde
        f = self.response.forms['genesismodifyrealmform']
        self.submit(f)
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        self.assertPresence("CdE", div="realm")
        self.assertPresence("verg. Veranstaltung")

        # change realm back to event
        f = self.response.forms['genesismodifyrealmform']
        self.submit(f)
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        self.assertPresence("Veranstaltungen", div="realm")
        self.assertNonPresence("verg. Veranstaltung")

        self.logout()

        self.login('annika')  # event-only admin
        self.traverse("Accountanfragen")
        self.assertPresence("Veranstaltungs-Accountanfragen")
        self.assertPresence("zorro@example.cde", div='request-1001')
        self.traverse({'href': '/core/genesis/1001/show'})
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        f = self.response.forms['genesisdecisionform']
        self.submit(f, button="decision", value=str(GenesisDecision.approve))
        link = self.fetch_link()
        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.approve),
            check_notification=False,
        )
        self.assertPresence(
            "Anfrage befindet sich nicht in der Begutachtung.", div="notifications"
        )
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        self.logout()
        self.get(link)
        self.assertTitle("Neues Passwort setzen")
        new_password = "long_saFe_37pass"
        f = self.response.forms['passwordresetform']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)
        new_user = {
            'id': 9,
            'username': "zorro@example.cde",
            'password': new_password,
            'given_names': "Zelda",
            'family_name': "Zeruda-Hime",
        }
        self.login(new_user)
        self.traverse({'href': '/core/self/show'})
        self.assertTitle("Zelda Zeruda-Hime")
        self.assertPresence("12345", div='address')

    @as_users('nina', 'paul')
    def test_genesis_ml(self) -> None:
        test_user = self.user
        self.logout()
        data = self.ML_GENESIS_DATA.copy()
        del data["realm"]
        self._genesis_request(data, realm=Realms.ml)
        self.login(test_user)
        self.traverse('Accountanfragen')
        self.assertTitle("Accountanfragen")
        self.assertPresence("zelda@example.cde", div='request-1001')
        self.traverse({"href": "/core/genesis/1001/show"})
        self.assertTitle(
            f"Accountanfrage von {self.ML_GENESIS_DATA['given_names']}"
            f" {self.ML_GENESIS_DATA['family_name']}"
        )

        f = self.response.forms['genesisdecisionform']
        self.submit(f, button="decision", value=str(GenesisDecision.approve))
        link = self.fetch_link()
        self.logout()
        self.get(link)
        self.assertTitle("Neues Passwort setzen")
        new_password = "long_saFe_37pass"
        f = self.response.forms['passwordresetform']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)
        new_user = {
            'username': "zelda@example.cde",
            'password': new_password,
            'given_names': "Zelda",
            'family_name': "Zeruda-Hime",
        }
        self.login(new_user)
        self.traverse({'href': '/core/self/show'})
        self.assertTitle("Zelda Zeruda-Hime")

    @storage
    @as_users('quintus', 'paul')  # quintus is cde-only, paul core-only admin
    def test_genesis_cde(self) -> None:
        user = self.user
        self.logout()

        # issue genesis request
        self.get('/core/genesis/request')
        self.assertTitle("Account anfordern")
        self.assertPresence("Die maximale Dateigröße ist 8 MB.")
        f = self.response.forms['genesisform']
        for field, entry in self.CDE_GENESIS_DATA.items():
            f[field] = entry
        self.submit(f, check_notification=False)
        self.assertNoLink('/db/core/genesis/attachment/')
        self.assertValidationError('attachment')
        f = self.response.forms['genesisform']
        f['notes'] = ""  # Do not send this to test upload permanance.
        with open(self.testfile_dir / "form.pdf", 'rb') as datafile:
            data = datafile.read()
        f['attachment'] = webtest.Upload(
            "my_participation_certificate.pdf", data, content_type="application/pdf"
        )
        self.submit(f, check_notification=False, check_mandatory_filled=False)
        self.assertValidationError("notes", "Darf nicht leer sein.")
        self.assertPresence("Anhang my_participation_certificate.pdf")
        saved_response = self.response
        self.traverse("my_participation_certificate.pdf")
        self.assertTrue(self.response.body.startswith(b"%PDF"))
        self.response = saved_response
        f = self.response.forms['genesisform']
        f['notes'] = "Gimme!"
        f['birthday'] = ""
        self.submit(f, check_notification=False)
        self.assertValidationError("birthday", "Darf nicht leer sein.")
        f['birthday'] = (now().date() + datetime.timedelta(days=5)).isoformat()
        self.submit(f, check_notification=False)
        self.assertValidationError("birthday", "muss in der Vergangenheit liegen.")
        f['birthday'] = (now().date() - datetime.timedelta(days=5)).isoformat()
        self.submit(f, check_notification=False)
        self.assertValidationWarning(
            "birthday", "Geburtstag war vor weniger als einem Jahr."
        )
        f = self.response.forms['genesisform']
        f[IGNORE_WARNINGS_NAME] = True
        self.submit(f)
        link = self.fetch_link()
        self.get(link)

        # verify correctness of genesis overview page
        self.login(user)
        self.traverse({'href': '/core'}, {'href': '/core/genesis/list'})
        self.assertTitle("Accountanfragen")
        self.assertPresence("zelda@example.cde")
        self.assertNonPresence("zorro@example.cde")
        if self.user_in('paul'):
            self.assertPresence("Mailinglisten-Accountanfragen")
            self.assertPresence("Michaela Mailcrawler")
            self.assertPresence("Veranstaltungs-Accountanfragen")
            self.assertPresence("Wolfgang Weihnacht")
        else:
            self.assertNonPresence("Mailinglisten-Accountanfragen")
            self.assertNonPresence("Michaela Mailcrawler")
            self.assertNonPresence("Veranstaltungs-Accountanfragen")
            self.assertNonPresence("Wolfgang Weihnacht")
        self.assertPresence("CdE-Mitglieds-Accountanfragen")
        self.assertPresence("Kristin Zeder")

        # modify genesis request
        self.traverse({'href': '/core/genesis/1001/show'})
        self.assertPresence("Gimme!")
        self.assertNonPresence("Zickzack")
        self.assertNonPresence("PfingstAkademie")
        self.traverse({'href': '/core/genesis/1001/modify'})
        self.assertTitle("Accountanfrage bearbeiten (Zelda Zeruda-Hime)")
        f = self.response.forms['genesismodifyform']
        f['birth_name'] = "Zickzack"
        f['pevent_id'] = 1
        self.submit(f, check_notification=False)
        self.assertValidationWarning(
            "birthday", "Geburtstag war vor weniger als einem Jahr."
        )
        f['birthday'] = self.CDE_GENESIS_DATA['birthday']
        self.submit(f)

        # select a past event
        self.assertPresence("Zickzack")
        self.assertNonPresence("Ganondorf")
        self.assertPresence("PfingstAkademie 2014")
        if self.user_in("paul"):
            self.assertNoLink("PfingstAkademie")
        else:
            saved = self.response
            self.traverse("PfingstAkademie 2014")
            self.assertTitle("PfingstAkademie 2014")
            self.response = saved

        # select a past course
        self.traverse("bearbeiten")
        f = self.response.forms['genesismodifyform']
        f['pcourse_id'] = 2
        f['pevent_id'] = ''
        self.submit(f, check_notification=False)
        self.assertValidationError('pevent_id', "nicht mit der angegebenen Vergangenen")

        self.assertNotHidden(".pcourse-nojs-info", ".pcourse-noevent-info")
        self.assertHidden(".pcourse-input", ".pcourse-nocourses-info")

        f = self.response.forms['genesismodifyform']
        f['pevent_id'] = ''
        f['pcourse_id'] = ''
        self.submit(f)
        self.traverse("bearbeiten")

        self.assertNotHidden(".pcourse-nojs-info", ".pcourse-noevent-info")
        self.assertHidden(".pcourse-input", ".pcourse-nocourses-info")

        f = self.response.forms['genesismodifyform']
        f['pevent_id'] = 2
        f['pcourse_id'] = ''
        self.submit(f)
        self.traverse("bearbeiten")

        self.assertNotHidden(".pcourse-nocourses-info")
        self.assertHidden(
            ".pcourse-nojs-info", ".pcourse-noevent-info", ".pcourse-input"
        )

        f = self.response.forms['genesismodifyform']
        f['pevent_id'] = 1
        f['pcourse_id'] = ''
        self.submit(f)
        self.traverse("bearbeiten")

        self.assertNotHidden(".pcourse-input")
        self.assertHidden(
            ".pcourse-nojs-info", ".pcourse-noevent-info", ".pcourse-nocourses-info"
        )

        f = self.response.forms['genesismodifyform']
        f['pcourse_id'] = 2
        self.submit(f)
        self.assertPresence("Goethe")
        if self.user_in("paul"):
            self.assertNoLink("Goethe")
        else:
            saved = self.response
            self.traverse("Goethe")
            self.assertTitle("Goethe zum Anfassen (PfingstAkademie 2014)")
            self.response = saved

        if self.user_in("paul"):
            # change realm to event
            f = self.response.forms['genesismodifyrealmform']
            self.submit(f)
            self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
            self.assertPresence("Veranstaltungen", div="realm")
            self.assertNonPresence("Goethe")
            self.assertNonPresence("Anhang herunterladen")

            # change realm back to cde, check that no data was lost
            f = self.response.forms['genesismodifyrealmform']
            self.submit(f)
            self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
            self.assertPresence("CdE", div="realm")
            self.assertPresence("Goethe")
            self.assertPresence("Anhang herunterladen")

        # modify username of genesis request
        self.traverse({'href': '/core/genesis/1001/modify'})
        self.assertTitle("Accountanfrage bearbeiten (Zelda Zeruda-Hime)")
        f = self.response.forms['genesismodifyform']
        f['username'] = 'zorro@example.cde'
        self.submit(f)
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        if self.user_in('quintus'):
            # attachment is hidden for ml account requests
            self.assertPresence("Anhang herunterladen")
            save = self.response
            self.traverse({'description': 'Anhang herunterladen'})
            with open(self.testfile_dir / "form.pdf", 'rb') as f:
                self.assertEqual(f.read(), self.response.body)
            self.response = save
        self.assertNonPresence("zelda@example.cde")
        self.assertPresence("zorro@example.cde")

        # accept genesis request
        f = self.response.forms['genesisdecisionform']

        # Set the sequence of persona ids to a different value, so other ids are not
        # accidently correct for the personas table.
        execsql("SELECT setval('core.personas_id_seq', 2000);")

        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.approve_grant_trial_membership),
        )

        # check for correct welcome mail
        mail = self.fetch_mail_content()
        self.assertIn("Zelda", mail)
        self.assertIn("Ein herzliches Willkommen", mail)
        self.assertIn("zum ersten Mal in unserer Datenbank anmeldest", mail)  # consent
        link = self.fetch_link()

        # Check wether link to account and reviewer work
        self.get("/core/genesis/1001/show")
        self.traverse({'href': "/core/persona/2001/"})
        self.get("/core/genesis/1001/show")
        self.traverse(self.user['default_name_format'])

        self.traverse({'href': '^/$'})
        if not self.user_in('quintus'):
            f = self.response.forms['adminshowuserform']
            f['phrase'] = "Zelda Zeruda-Hime"
            self.submit(f)
            self.assertTitle("Zelda Zeruda-Hime")
            self.assertPresence("0,00 €", div="balance")
            self.assertPresence("Probemitglied", div="cde-membership")
        self.logout()
        self.get(link)
        self.assertTitle("Neues Passwort setzen")
        new_password = "long_saFe_37pass"
        f = self.response.forms['passwordresetform']
        f['new_password'] = new_password
        f['new_password2'] = new_password
        self.submit(f)
        new_user = {
            'username': "zorro@example.cde",
            'password': new_password,
            'given_names': "Zelda",
            'family_name': "Zeruda-Hime",
        }
        self.login(new_user)
        self.traverse({'href': '/core/self/show'})
        self.assertTitle("Zelda Zeruda-Hime")
        self.assertCheckbox(True, "paper_expuls_checkbox")
        self.assertPresence("12345")
        self.assertPresence("Zickzack")
        self.assertPresence("PfingstAkademie 2014")
        self.assertPresence("Goethe")
        self.traverse({'href': '/cde'})
        self.assertTitle('CdE-Mitgliederbereich')
        self.traverse('Linksammlung')

    @as_users("paul")
    def test_genesis_overview(self) -> None:

        def assert_account_presence(ml: bool, event: bool, cde: bool) -> None:
            self.assertTitle("Accountanfragen")
            ml_msg = "keine Mailinglisten-Accountanfragen zur Bestätigung aus."
            if ml:
                self.assertPresence("Michaela Mailcrawler", div="current-cases")
                self.assertNonPresence("Michaela Mailcrawler", div="concluded-cases")
                self.assertNonPresence(ml_msg)
            else:
                self.assertNonPresence("Michaele Mailcrawler", div="current-cases")
                self.assertPresence("Michaela Mailcrawler", div="concluded-cases")
                self.assertPresence(ml_msg)
            event_msg = "keine Veranstaltungs-Accountanfragen zur Bestätigung aus."
            if event:
                self.assertPresence("Wolfgang Weihnacht", div="current-cases")
                self.assertNonPresence("Wolfgang Weihnacht", div="concluded-cases")
                self.assertNonPresence(event_msg)
            else:
                self.assertNonPresence("Wolfgang Weihnacht", div="current-cases")
                self.assertPresence("Wolfgang Weihnacht", div="concluded-cases")
                self.assertPresence(event_msg)
            cde_msg = "keine CdE-Mitglieds-Accountanfragen zur Bestätigung aus."
            if cde:
                self.assertPresence("Kristin Zeder", div="current-cases")
                self.assertNonPresence("Kristin Zeder", div="concluded-cases")
                self.assertNonPresence(cde_msg)
            else:
                self.assertNonPresence("Kristin Zeder", div="current-cases")
                self.assertPresence("Kristin Zeder", div="concluded-cases")
                self.assertPresence(cde_msg)

        self.traverse("Accountanfragen")

        # check default
        assert_account_presence(ml=True, event=True, cde=True)

        # decide ml request
        self.traverse({"href": "/core/genesis/1/show"})
        self.assertTitle("Accountanfrage von Michaela Mailcrawler")
        self._decide_genesis_case(GenesisDecision.approve)
        assert_account_presence(ml=False, event=True, cde=True)

        # decide cde request
        self.traverse({"href": "/core/genesis/3/show"})
        self.assertTitle("Accountanfrage von Kristin Zeder")
        self.traverse("Accountanfrage bearbeiten")
        f = self.response.forms['genesismodifyform']
        f["pevent_id"] = 1
        self.submit(f)
        self._decide_genesis_case(GenesisDecision.approve_grant_trial_membership)
        assert_account_presence(ml=False, event=True, cde=False)

        # decide event request
        self.traverse({"href": "/core/genesis/2/show"})
        self.assertTitle("Accountanfrage von Wolfgang Weihnacht")
        self._decide_genesis_case(GenesisDecision.deny, check=False)
        assert_account_presence(ml=False, event=False, cde=False)

        self.assertNoLink("/core/persona/1003/show")
        self.traverse({"href": "/core/persona/1001/show"})
        self.assertTitle("Michaela Mailcrawler")

    def test_genesis_name_collision(self) -> None:
        self.get('/')
        self.traverse({'description': 'Account anfordern'})
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in self.ML_GENESIS_DATA.items():
            f[field] = entry
        # Submit once
        self.submit(f)
        # Submit twice
        self.submit(f, check_notification=False)
        self.assertPresence("Bestätigungsmail erneut versendet.", div="notifications")
        link = self.fetch_link()
        self.get(link)
        self.follow()
        # Submit thrice
        self.submit(f, check_notification=False)
        self.assertPresence(
            "Deine Anfrage wartet derzeit auf Bestätigung.", div="notifications"
        )
        self.get('/')
        self.traverse({'description': 'Account anfordern'})
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        f['given_names'] = "Berta"
        f['family_name'] = "Beispiel"
        f['username'] = "berta@example.cde"
        f['notes'] = "Gimme!"
        f['realm'] = Realms.ml
        # Submit once
        self.submit(f, check_notification=False)
        self.assertPresence("E-Mail-Adresse bereits vorhanden.", div="notifications")
        user = USER_DICT['vera']
        self.login(user)
        self.traverse({'description': 'Account-Log'})
        f = self.response.forms['logshowform']
        f['codes'] = [const.CoreLogCodes.genesis_request]
        self.submit(f)
        self.assertTitle("Account-Log [1–1 von 1]")
        self.admin_view_profile("hades")
        self.traverse("Account wiederherstellen")
        f = self.response.forms['dearchivepersonaform']
        f['new_username'] = self.ML_GENESIS_DATA['username']
        self.submit(f, check_notification=False)
        self.assertValidationError(
            'new_username', "Ein Account mit dieser E-Mail-Adresse existiert bereits."
        )

    def test_genesis_verification_mail_resend(self) -> None:
        self.get('/')
        self.traverse({'description': 'Account anfordern'})
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in self.ML_GENESIS_DATA.items():
            f[field] = entry
        self.submit(f)
        self.assertTrue(self.fetch_mail_content())
        self.submit(f)
        self.assertPresence("Bestätigungsmail erneut versendet.", div="notifications")
        self.assertTrue(self.fetch_mail_content())

    def test_genesis_postal_code(self) -> None:
        self.get('/')
        self.traverse({'description': 'Account anfordern'})
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in self.EVENT_GENESIS_DATA.items():
            f[field] = entry
        f['country'] = "DE"
        f['postal_code'] = "Z-12345"
        self.submit(f, check_notification=False)
        self.assertPresence("Ungültige Postleitzahl.")
        f['country'] = "AQ"
        self.submit(f)

    def test_genesis_birthday(self) -> None:
        self.get('/')
        self.traverse({'description': 'Account anfordern'})
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in self.EVENT_GENESIS_DATA.items():
            f[field] = entry
        f['birthday'] = "2222-06-05"
        self.submit(f, check_notification=False)
        self.assertValidationError(
            "birthday", "Ein Geburtsdatum muss in der Vergangenheit liegen."
        )

    def test_genesis_missing_data(self) -> None:
        self.get('/')
        self.traverse({'description': 'Account anfordern'})
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in self.EVENT_GENESIS_DATA.items():
            f[field] = entry
        f['notes'] = ""
        self.submit(f, check_notification=False, check_mandatory_filled=False)
        self.assertValidationError("notes", "Darf nicht leer sein.")

    def test_genesis_modify(self) -> None:
        self._genesis_request(self.EVENT_GENESIS_DATA)

        admin = USER_DICT["vera"]
        self.login(admin)
        self.traverse({'description': 'Accountanfrage'})
        self.traverse({"href": "/core/genesis/1001/show"})
        self.assertTitle("Accountanfrage von Zelda Zeruda-Hime")
        self.traverse('Accountanfrage bearbeiten')
        f = self.response.forms['genesismodifyform']
        f['family_name'] = "Zeruda"
        self.submit(f)
        self.assertTitle("Accountanfrage von Zelda Zeruda")

        self.traverse('Accountanfrage bearbeiten')
        f = self.response.forms['genesismodifyform']
        f['gender'] = const.Genders.female
        f['birthday'] = "1987-06-05"
        f['address'] = "An der Eiche"
        f['postal_code'] = "12345"
        f['location'] = "Marcuria"
        f['country'] = "AQ"
        self.submit(f)
        self.assertPresence("An der Eiche", div='address')
        self.assertPresence("Antarktis", div='address')

        self.traverse('Accountanfrage bearbeiten')
        f = self.response.forms['genesismodifyform']
        f['birthday'] = "1987-06-05"
        self.submit(f)

        # Check that we cannot assign a username that is already taken.
        f['username'] = self.user['username']
        self.submit(f, check_notification=False)
        self.assertValidationError("username", "Emailadresse bereits vergeben.")
        self.traverse("Abbrechen")

        self.assertTitle("Accountanfrage von Zelda Zeruda")
        f = self.response.forms['genesisdecisionform']
        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.approve),
            check_notification=False,
        )

    def _create_genesis_doppelganger(
        self,
        user: UserIdentifier | None = None,
        realm: Realms = Realms.ml,
        unique_username: bool = False,
    ) -> UserObject:
        # Create a new request almost identical to the current or given user.
        user = get_user(user or self.user)

        # Decide on data fields depending on realm.
        if realm == Realms.ml:
            data_fields = self.ML_GENESIS_DATA
        elif realm == Realms.event:
            data_fields = self.EVENT_GENESIS_DATA
        elif realm == Realms.cde:  # pragma: no cover
            data_fields = self.CDE_GENESIS_DATA
        else:
            self.fail(f"Doppelganger test-helper not implemented for {realm!r}-realm.")

        # Override default fields with current user.
        dg_data = data_fields.copy()
        for k in dg_data.keys() & user.keys():
            dg_data[k] = user[k]

        dg_data["notes"] = "Bestimmt jemand anderes1"
        dg_data["realm"] = realm
        # Select a unique username. For repeated use, specify `unique_username=True`.
        prefix = str(random.randint(10**5, 10**7)) if unique_username else ""
        dg_data["username"] = prefix + "notme@example.cde"

        self._genesis_request(dg_data)
        return dg_data

    @as_users("vera")
    def test_genesis_doppelganger(self) -> None:
        dg_data = self._create_genesis_doppelganger()
        log_expectation = [
            {
                'code': const.CoreLogCodes.genesis_request,
                'change_note': dg_data['username'],
            },
            {
                'code': const.CoreLogCodes.genesis_verified,
                'change_note': dg_data['username'],
            },
        ]

        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1001/show"})
        self.assertTitle(
            f"Accountanfrage von {self.user['given_names']} {self.user['family_name']}"
        )
        self.assertPresence("Ähnliche Accounts")
        self.assertPresence(self.user['username'], div="doppelgangers")
        f = self.response.forms['genesisdecisionform']
        # Rejection causes info not success notification.
        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.deny),
            check_notification=False,
            verbose=True,
        )
        self.assertPresence("Anfrage abgewiesen", div="notifications")
        log_expectation.append({
            'code': const.CoreLogCodes.genesis_rejected,
            'change_note': dg_data['username'],
        })

        # Create two almost identical requests, approve one and check that the second
        # one finds a doppelgänger.
        self._genesis_request(self.EVENT_GENESIS_DATA)
        log_expectation.extend([
            {
                'code': const.CoreLogCodes.genesis_request,
                'change_note': self.EVENT_GENESIS_DATA['username'],
            },
            {
                'code': const.CoreLogCodes.genesis_verified,
                'change_note': self.EVENT_GENESIS_DATA['username'],
            },
        ])
        alternate_username = "notzelda@example.cde"
        self._genesis_request(
            dict(self.EVENT_GENESIS_DATA, username=alternate_username)
        )
        log_expectation.extend([
            {
                'code': const.CoreLogCodes.genesis_request,
                'change_note': alternate_username,
            },
            {
                'code': const.CoreLogCodes.genesis_verified,
                'change_note': alternate_username,
            },
        ])

        # Approve the first request.
        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1002/show"})
        self.assertTitle(
            f"Accountanfrage von {self.EVENT_GENESIS_DATA['given_names']}"
            f" {self.EVENT_GENESIS_DATA['family_name']}"
        )
        self.assertPresence(self.EVENT_GENESIS_DATA["username"])
        self.assertNonPresence("Ähnliche Accounts")
        self.assertNonPresence("Wiederherstellen", div="genesisdecisionform")
        f = self.response.forms['genesisdecisionform']
        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.approve),
        )
        new_persona_id = 1001
        log_expectation.extend([
            {
                'code': const.CoreLogCodes.persona_creation,
                'persona_id': new_persona_id,
            },
            {
                'code': const.CoreLogCodes.genesis_approved,
                'change_note': self.EVENT_GENESIS_DATA['username'],
                'persona_id': new_persona_id,
            },
            {
                'code': const.CoreLogCodes.password_reset_cookie,
                'persona_id': new_persona_id,
            },
        ])

        # Check that the first username exists and the alternate one does not.
        self.assertTrue(
            self.core.verify_existence(self.key, self.EVENT_GENESIS_DATA['username'])
        )
        self.assertFalse(
            self.core.verify_existence(
                self.key, alternate_username, include_genesis=False
            )
        )

        # Check that the second request finds the new account as a doppelgänger and
        # update that account to the alternate username.
        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1003/show"})
        self.assertTitle(
            f"Accountanfrage von {self.EVENT_GENESIS_DATA['given_names']}"
            f" {self.EVENT_GENESIS_DATA['family_name']}"
        )
        self.assertPresence(alternate_username)
        self.assertPresence("Ähnliche Accounts")
        self.assertPresence(self.EVENT_GENESIS_DATA['username'], div="doppelgangers")
        # user has already event realm, no need to add it
        self.assertNonPresence("Bereich hinzufügen.", div="doppelgangers")
        save = self.response
        self.traverse(self.EVENT_GENESIS_DATA['family_name'])
        self.response = save

        # Check that a cde genesis request cannot be merged into a non-cde account.
        f = self.response.forms['genesismodifyrealmform']
        self.submit(f)
        self.assertPresence(
            "Vor dem Zusammenführen musst du diesem Account", div="doppelgangers"
        )
        self.assertPresence("CdE Bereich hinzufügen.", div="doppelgangers")
        f = self.response.forms['genesisdecisionform']
        # Set persona_id to the value of the second radio button.
        f['persona_id'] = f['persona_id'].options[1][0]
        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.approve_grant_trial_membership),
            check_notification=False,
        )
        self.assertPresence(
            "Account kann nicht aktualisiert werden."
            " Füge zunächst folgenden Bereich hinzu: CdE.",
            div="notifications",
        )
        # Repair the request.
        f = self.response.forms['genesismodifyrealmform']
        self.submit(f)

        # Now merge the genesis request into the existing account.
        # Submit without selecting doppelganger.
        f = self.response.forms['genesisdecisionform']
        f['persona_id'] = f['persona_id'].options[1][0]
        f["resend_welcome_mail"].checked = True
        self.submit(f, button="decision", value=str(GenesisDecision.approve))
        self.assertPresence("Account aktualisiert", div="notifications")
        mailtext = self.fetch_mail_content()
        self.assertIn("Dein Account für die CdE-Datenbank wurde erstellt.", mailtext)
        log_expectation.extend([
            {
                'code': const.CoreLogCodes.genesis_change,
                'persona_id': None,
                'change_note': alternate_username,
            },
            {
                'code': const.CoreLogCodes.genesis_change,
                'persona_id': None,
                'change_note': alternate_username,
            },
            {
                'code': const.CoreLogCodes.username_change,
                'persona_id': new_persona_id,
                'change_note': alternate_username,
            },
            {
                'code': const.CoreLogCodes.genesis_merged,
                'change_note': alternate_username,
                'persona_id': new_persona_id,
            },
            {
                'code': const.CoreLogCodes.password_reset_cookie,
                'persona_id': new_persona_id,
            },
        ])

        self.assertLogEqual(
            log_expectation, realm="core", offset=len(self.get_sample_data("core.log"))
        )

        # Check that the first username no longer exists, but the alternate one does.
        self.assertFalse(
            self.core.verify_existence(self.key, self.EVENT_GENESIS_DATA['username'])
        )
        self.assertTrue(self.core.verify_existence(self.key, alternate_username))

    @storage
    @as_users("vera")
    def test_genesis_doppelganger_archive_persistence(self) -> None:
        # issue a genesis request
        self._genesis_request(self.CDE_GENESIS_DATA)
        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1001/show"})
        self.assertTitle(
            f"Accountanfrage von {self.CDE_GENESIS_DATA['given_names']}"
            f" {self.CDE_GENESIS_DATA['family_name']}"
        )
        self._decide_genesis_case(
            GenesisDecision.approve_grant_trial_membership, check=False
        )
        self.assertNotification("müssen eine vergangene Veranstaltung enthalten")
        self.traverse("Accountanfrage bearbeiten")
        f = self.response.forms['genesismodifyform']
        f["pevent_id"] = 1
        self.submit(f)
        self._decide_genesis_case(GenesisDecision.approve_grant_trial_membership)
        new_persona_id = 1001

        # archive the new user
        self.traverse("Index")
        f = self.response.forms['adminshowuserform']
        f['phrase'] = new_persona_id
        self.submit(f)
        f = self.response.forms["archivepersonaform"]
        f["note"] = "Archived for testing."
        f["ack_delete"].checked = True
        self.submit(f)
        self.assertPresence("Der Account ist archiviert.", div='archived')

        # issue a new genesis request with almost identical data
        alternate_username = f"asdf{self.CDE_GENESIS_DATA['username']}"
        self._genesis_request(
            dict(
                self.CDE_GENESIS_DATA, username=alternate_username, mobile="06597620191"
            )
        )
        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1002/show"})
        self.assertTitle(
            f"Accountanfrage von {self.CDE_GENESIS_DATA['given_names']}"
            f" {self.CDE_GENESIS_DATA['family_name']}"
        )
        self.assertPresence(alternate_username)
        self.traverse("Accountanfrage bearbeiten")
        f = self.response.forms['genesismodifyform']
        f["pevent_id"] = 1
        self.submit(f)
        self._decide_genesis_case(
            GenesisDecision.approve_grant_trial_membership, persona_id=1001
        )

        # Check that the data of the second genesis request persisted
        self.traverse(
            "Änderungen prüfen",
            f"{self.CDE_GENESIS_DATA['given_names']}"
            f" {self.CDE_GENESIS_DATA['family_name']}",
        )
        self.assertPresence("Mobiltelefon – +49 6597 620191")

    @as_users("vera")
    def test_genesis_dearchive_doppelganger(self) -> None:
        hades = get_user("hades")
        self._create_genesis_doppelganger(hades)
        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1001/show"})
        self.assertTitle(
            f"Accountanfrage von {hades['given_names']} {hades['family_name']}"
        )
        self.assertPresence(
            f"{hades['given_names']} {hades['family_name']}", div="doppelgangers"
        )
        self.assertPresence("(archiviert)", div="doppelgangers")
        f = self.response.forms['genesisdecisionform']
        f['persona_id'] = hades["DB-ID"]
        self.submit(f, button="decision", value=str(GenesisDecision.approve))
        self.assertPresence("Account aktualisiert.", div="notifications")

    def _decide_genesis_case(
        self,
        decision: GenesisDecision,
        persona_id: int | None = None,
        check: bool = True,
    ) -> None:
        f = self.response.forms['genesisdecisionform']
        if persona_id:
            f['persona_id'] = cdedbid_filter(persona_id)
        self.submit(f, button='decision', value=str(decision), check_notification=check)

    @as_users("annika")
    def test_genesis_insufficient_admin(self) -> None:
        existing_user = get_user("berta")
        with self.switch_user("anton"):
            dg_data_1 = self._create_genesis_doppelganger(
                existing_user, realm=Realms.ml
            )
            self.traverse("Accountanfragen")
            self.traverse({"href": "/core/genesis/1001/show"})
            self.assertTitle(
                f"Accountanfrage von {dg_data_1['given_names']}"
                f" {dg_data_1['family_name']}"
            )
            self.assertPresence(dg_data_1["username"])
            self._decide_genesis_case(GenesisDecision.approve)
            dg_data_2 = self._create_genesis_doppelganger(
                existing_user, realm=Realms.event, unique_username=True
            )
            self.traverse("Accountanfragen")
            self.traverse({"href": "/core/genesis/1002/show"})
            self.assertTitle(
                f"Accountanfrage von {dg_data_2['given_names']}"
                f" {dg_data_2['family_name']}"
            )
            self.assertPresence(dg_data_2["username"])
            self._decide_genesis_case(GenesisDecision.approve)
        dg_data_3 = self._create_genesis_doppelganger(
            existing_user, realm=Realms.event, unique_username=True
        )
        self.traverse("Accountanfragen")
        self.traverse({"href": "/core/genesis/1003/show"})
        self.assertTitle(
            f"Accountanfrage von {dg_data_3['given_names']} {dg_data_3['family_name']}"
        )
        self.assertPresence(dg_data_3["username"])

        self.assertPresence(existing_user['given_names'], div="doppelgangers")
        self.assertPresence(existing_user['family_name'], div="doppelgangers")
        self.assertPresence(existing_user['username'], div="doppelgangers")
        self.assertPresence(dg_data_1['username'], div="doppelgangers")
        self.assertPresence(dg_data_2['username'], div="doppelgangers")

        # Update exisitng accounts.

        # The original user. This option is disabled, but webtest allows it anyway.
        self.assertFalse(self.core.is_relative_admin(self.key, existing_user['id']))
        with self.assertRaises(PrivilegeError):
            self._decide_genesis_case(GenesisDecision.approve, existing_user['id'])

        # The ml-user. This option is disabled, but webtest allows it anyway.
        self.assertFalse(self.core.is_relative_admin(self.key, 1001))
        self._decide_genesis_case(GenesisDecision.approve, persona_id=1001, check=False)
        self.assertPresence(
            "Account kann nicht aktualisiert werden.", div="notifications"
        )

        # The event user. This option should work.
        self.assertTrue(self.core.is_relative_admin(self.key, 1002))
        self._decide_genesis_case(GenesisDecision.approve, persona_id=1002)

    def test_genesis_tor_block(self) -> None:
        self.get('/core/genesis/request')
        self.assertTitle("Account anfordern")
        f = self.response.forms['genesisform']
        for field, entry in self.ML_GENESIS_DATA.items():
            f[field] = entry
        self.submit(
            f,
            extra_environ={"REMOTE_ADDR": next(iter(get_tor_exit_nodes()))},
            check_notification=False,
        )
        self.assertNotification("Accountanfrage via TOR exit node blockiert.", "error")

    @storage
    def test_genesis_upgrade(self) -> None:
        with self.switch_user("simon"):
            # Check links to get to the upgrade page.
            self.traverse("Simon", "Mitgliedschaft beantragen")
            self.assertTitle("CdE-Mitgliedschaft beantragen")
            self.traverse("Veranstaltungen", "Große Testakademie", "Anmelden")
            self.assertPresence("kein CdE-Mitglied bist, musst Du möglicherweise einen")
            self.traverse("deine Mitgliedschaft im CdE beantragen")
            self.assertTitle("CdE-Mitgliedschaft beantragen")

            # Submit Simons upgrade request.
            f = self.response.forms["genesis-upgrade"]
            self.submit(f, check_notification=False)
            msg = "Eine Datei muss hochgeladen oder eine Vergangene Veranstaltung"
            # No error at the field, because it is not shown, since there are no
            #  past events to choose from.
            # self.assertValidationError("pevent_id", msg)
            self.assertValidationError("attachment", msg)
            f = self.response.forms["genesis-upgrade"]
            # simon participated at no past event
            with self.assertRaisesRegex(
                AssertionError, "No field by the name 'pevent_id' found"
            ):
                f["pevent_id"] = 1
            with open(self.testfile_dir / "form.pdf", 'rb') as datafile:
                data = datafile.read()
            f["attachment"] = webtest.Upload(
                "file.pdf", data, content_type="application/pdf"
            )
            self.submit(f)

        def _submit_emilia() -> None:
            with self.switch_user("emilia"):
                # Submit Emilias upgrade request.
                self.traverse("Emilia", "Mitgliedschaft beantragen")
                self.assertTitle("CdE-Mitgliedschaft beantragen")
                f = self.response.forms["genesis-upgrade"]
                f["pevent_id"].select(text="PfingstAkademie 2014")
                self.submit(f)

                # Submitting an upgrade request multiple times is disallowed
                self.get("/core/genesis/upgrade")
                self.assertNotification("Du hast bereits eine laufende Upgradeanfrage.")

        _submit_emilia()

        # Approve both upgrade requests.
        with self.switch_user("quintus"):
            self.traverse("Accountanfragen", "Details")
            self.assertTitle("Upgradeanfrage von Emilia Eventis")
            self.assertPresence("PfingstAkademie 2014")
            f = self.response.forms["genesisdecisionform"]
            self.submit(
                f,
                button="decision",
                value=str(GenesisDecision.approve),
                check_notification=False,
            )
            self.assertNotification(
                "Nur Core-Admins können Accountupgrades bestätigen."
            )
            self.submit(
                f,
                button="decision",
                value=str(GenesisDecision.deny),
                check_notification=False,
            )
            self.assertNotification("Anfrage abgewiesen.")

            self.assertTitle("Accountanfragen")
            self.traverse("Emilia Eventis")
            self.assertTitle("Upgradeanfrage von Emilia Eventis")
            self.assertNotIn("genesisdecisionform", self.response.forms)

        _submit_emilia()

        with self.switch_user("vera"):
            self.admin_view_profile("emilia")
            self.assertNonPresence("CdE", div="has-realm")

            self.admin_view_profile("simon")
            self.assertNonPresence("CdE", div="has-realm")

            self.traverse("Accountanfragen", "Details")
            self.assertTitle("Upgradeanfrage von Emilia Eventis")
            self.assertPresence("PfingstAkademie 2014")
            f = self.response.forms["genesisdecisionform"]
            self.submit(f, button="decision", value=str(GenesisDecision.approve))

            self.traverse("Accountanfragen", "Details")
            self.assertTitle("Upgradeanfrage von Simon Struktur")
            f = self.response.forms["genesisdecisionform"]
            self.traverse("Anhang herunterladen")
            self.assertTrue(self.response.body.startswith(b"%PDF"))
            self.submit(
                f,
                button="decision",
                value=str(GenesisDecision.approve_grant_trial_membership),
            )

            self.admin_view_profile("emilia")
            self.assertPresence("CdE", div="has-realm")

            self.admin_view_profile("simon")
            self.assertPresence("CdE", div="has-realm")

    def test_resolve_api(self) -> None:
        at = urllib.parse.quote_plus('@')
        token_key = model_droid.APIToken.request_header_key
        resolve_token = model_droid.CyberAkaResolveToken.get_token_string(
            self.secrets['API_TOKENS']['resolve']
        )
        self.get(
            f'/core/api/resolve?username=%20bErTa{at}example.CDE%20',
            headers={token_key: resolve_token},
        )
        self.assertEqual(
            self.response.json,
            {
                "given_names": USER_DICT["berta"]["given_names"],
                "family_name": "Beispiel",
                "is_member": True,
                "personas.id": 2,
                "username": "berta@example.cde",
            },
        )
        self.get(
            f'/core/api/resolve?username=anton{at}example.cde',
            headers={token_key: resolve_token},
        )
        self.assertEqual(
            self.response.json,
            {
                "given_names": USER_DICT["anton"]["given_names"],
                "family_name": "Administrator",
                "is_member": True,
                "personas.id": 1,
                "username": "anton@example.cde",
            },
        )
        self.get(
            '/core/api/resolve?username=antonatexample.cde',
            headers={token_key: resolve_token},
        )
        self.assertEqual(
            self.response.json,
            {
                'error': ["('username', ValueError('Must be a valid email address.'))"],
            },
        )
        self.get('/core/api/resolve', status=403)

    @prepsql("DELETE FROM ml.subscription_states")
    @prepsql("""
        INSERT INTO ml.subscription_states
            (mailinglist_id, persona_id, subscription_state)
        VALUES
            -- One other subscriber on list 1.
            (1, 1, 1), (1, 2, 1),
            -- Two other subscribers on list 2.
            (2, 1, 1), (2, 2, 10), (2, 3, 30),
                -- Some more non-subscribers on list 2.
                (2, 4, 2), (2, 5, 11), (2, 6, 20), (2, 7, 40)
    """)
    def test_zammad_resolve_api(self) -> None:
        at = urllib.parse.quote_plus('@')
        token_key = model_droid.APIToken.request_header_key
        token = model_droid.ZammadResolveToken.get_token_string(
            self.secrets['API_TOKENS']['zammad_resolve']
        )
        url = "/core/api/zammad/address"
        headers = {token_key: token, "accepts": "application/json"}
        self.get(url, status=403)
        self.get(url, headers={token_key: token}, status=400)
        self.assertEqual(
            "400 Validation failed! username: Must not be empty.", self.response.status
        )
        self.get(
            f"{url}?username=abc{at}example.cde",
            headers=headers,
            status=404,
        )
        self.assertEqual("404 Username not found.", self.response.status)
        self.get(
            f"{url}?username=%20bErTa{at}example.CDE%20",
            headers=headers,
        )
        self.assertEqual(self.response.json, {"persona_id": "DB-2-7"})
        self.get(
            f"{url}?username=anton{at}example.cde",
            headers=headers,
        )
        self.assertEqual(self.response.json, {"persona_id": "DB-1-9"})

        url2 = "/core/api/zammad/persona"

        self.get(url2, status=403)
        self.get(url2, headers=headers, status=400)
        self.assertEqual(
            "400 Validation failed! persona_id: Must not be empty.",
            self.response.status,
        )
        self.get(
            f"{url2}?persona_id=1",
            headers=headers,
            status=400,
        )
        self.assertEqual(
            "400 Validation failed! persona_id: Wrong formatting.",
            self.response.status,
        )
        self.get(
            f"{url2}?persona_id=DB-1-X",
            headers=headers,
            status=400,
        )
        self.assertEqual(
            "400 Validation failed! persona_id: Checksum failure.",
            self.response.status,
        )
        self.get(
            f"{url2}?persona_id=DB-100000-4",
            headers=headers,
            status=404,
        )
        self.assertEqual("404 Persona 100000 not found.", self.response.status)
        self.get(
            f"{url2}?persona_id=DB-2-7",
            headers=headers,
        )
        self.assertEqual(
            self.response.json,
            {
                "given_names": USER_DICT["berta"]["given_names"],
                "nickname": "Bindi",
                "family_name": USER_DICT["berta"]["family_name"],
                "foto": "https://localhost/core/foto/e83e5a2d36462d6810108d6a5fb556dcc6ae210a580bfe4f6211fe925e61ffbec03e425a3c06bea24333cc17797fc29b047c437ef5beb33ac0f570c6589d64f9",
                "username": USER_DICT["berta"]["username"],
            },
        )
        self.get(
            f"{url2}?persona_id=DB-1-9",
            headers=headers,
        )
        self.assertEqual(
            self.response.json,
            {
                "given_names": USER_DICT["anton"]["given_names"],
                "nickname": None,
                "family_name": USER_DICT["anton"]["family_name"],
                "foto": None,
                "username": USER_DICT["anton"]["username"],
            },
        )

        url3 = "/core/api/zammad/subscribers"

        self.get(url3, status=403)

        self.assertEqual(-1, self.conf["ZAMMAD_SYSTEM_USER_PERSONA_ID"])
        with self.assertRaises(ValueError):
            self.get(url3, headers=headers, status=500)

        with self.conf.with_overrides(ZAMMAD_SYSTEM_USER_PERSONA_ID=1):
            self.get(url3, headers=headers)
            self.assertEqual(
                self.response.json,
                {
                    "announce@lists.cde-ev.de": ["DB-2-7"],
                    "werbung@lists.cde-ev.de": ["DB-2-7", "DB-3-5"],
                },
            )

    @as_users("janis")
    def test_markdown_endpoint(self) -> None:
        self.post('/core/markdown/parse', {'md_str': '**bold** <script></script>'})
        expectation = "<p><strong>bold</strong> &lt;script&gt;&lt;/script&gt;</p>"
        self.assertEqual(expectation, self.response.text)

    def test_log(self) -> None:
        user = USER_DICT['vera']
        logs = []
        # First: generate data
        # request two new accounts
        self._genesis_request(self.ML_GENESIS_DATA)
        logs.append(const.CoreLogCodes.genesis_request)
        logs.append(const.CoreLogCodes.genesis_verified)

        event_genesis = self.EVENT_GENESIS_DATA.copy()
        event_genesis['username'] = "tester@example.cde"
        self._genesis_request(event_genesis)
        logs.append(const.CoreLogCodes.genesis_request)
        logs.append(const.CoreLogCodes.genesis_verified)

        # approve the account requests
        self.login(user)
        self.traverse("Accountanfragen", "Details", "Accountanfrage bearbeiten")
        f = self.response.forms['genesismodifyform']
        f['pevent_id'] = 1
        self.submit(f)
        self.traverse("Accountanfrage bearbeiten")
        f = self.response.forms['genesismodifyform']
        f['pcourse_id'] = 1
        self.submit(f)
        f = self.response.forms['genesisdecisionform']
        self.submit(
            f,
            button="decision",
            value=str(GenesisDecision.approve_grant_trial_membership),
        )
        logs.append(const.CoreLogCodes.genesis_change)
        logs.append(const.CoreLogCodes.genesis_change)
        logs.append(const.CoreLogCodes.persona_creation)
        logs.append(const.CoreLogCodes.genesis_approved)
        logs.append(const.CoreLogCodes.password_reset_cookie)

        self.traverse("Details")
        f = self.response.forms['genesisdecisionform']
        self.submit(f, button="decision", value=str(GenesisDecision.approve))
        logs.append(const.CoreLogCodes.persona_creation)
        logs.append(const.CoreLogCodes.genesis_approved)
        logs.append(const.CoreLogCodes.password_reset_cookie)

        # make janis assembly user
        self.admin_view_profile('janis')
        self.traverse({'description': 'Bereich hinzufügen'})
        f = self.response.forms['realmselectionform']
        f['target_realm'] = Realms.assembly
        self.submit(f)
        f = self.response.forms['promotionform']
        f['change_note'] = promotion_change_note = "trivial promotion"
        self.submit(f)
        logs.append(const.CoreLogCodes.realm_change)

        # change berta's user name
        self.admin_view_profile('berta')
        self.traverse({'href': '/username/adminchange'})
        f = self.response.forms['usernamechangeform']
        f['new_username'] = "bertalotta@example.cde"
        self.submit(f)
        logs.append(const.CoreLogCodes.username_change)

        # Now check it
        self.traverse({'description': 'Index'}, {'description': 'Account-Log'})
        self.log_pagination("Account-Log", tuple(enumerate(logs, start=1001)))
        f = self.response.forms["logshowform"]
        f["codes"] = [
            const.CoreLogCodes.genesis_verified,
            const.CoreLogCodes.realm_change,
            const.CoreLogCodes.username_change,
        ]
        self.submit(f)
        self.assertPresence(promotion_change_note)
        self.assertPresence("zelda@example.cde")
        self.assertPresence("bertalotta@example.cde")

    @as_users("katarina")
    def test_auditor(self) -> None:
        realm_logs = {
            "Index": ("Account-Log", "Änderungs-Log"),
            "Mitglieder": ("CdE-Log", "Finanz-Log"),
            "Veranstaltungen": ("Log", "Verg.-Veranstaltungen-Log"),
            "Mailinglisten": ("Log",),
            "Versammlungen": ("Log",),
        }
        for realm, logs in realm_logs.items():
            self.traverse(realm, *logs, realm)
            self._click_admin_view_button("Kassenprüfer")
            for log in logs:
                self.assertNonPresence(log, div="sidebar-navigation")
            self._click_admin_view_button("Kassenprüfer")

    def test_contact(self) -> None:
        with self.switch_user("emilia"):
            self.get("/core/contact/?to=vorstand@cde-ev.de")
            f = self.response.forms['contactform']
            self.assertEqual(f['to'].value, 'vorstand@cde-ev.de')

            self.get("/core/contact/?to=malicious-actor@example.edc")
            f = self.response.forms['contactform']
            self.assertEqual(f['to'].value, '')

            self.traverse("Kontakt")
            f = self.response.forms['contactform']
            self.submit(f, check_notification=False, check_mandatory_filled=False)
            self.assertValidationError('to', "Darf nicht leer sein.")
            self.assertValidationError('anonymous', "Darf nicht leer sein.")
            self.assertValidationError('subject', "Darf nicht leer sein.")
            self.assertValidationError('msg', "Darf nicht leer sein.")

            f['to'].force_value("test@example.cde")
            self.submit(f, check_notification=False, check_mandatory_filled=False)
            self.assertValidationError('to', "Unzulässige Auswahl.")

            for recipient in self.conf["CONTACT_ADDRESSES"]:
                f['to'] = recipient
            f['subject'] = subject = "Ich habe ein Problem!"
            f['anonymous'] = "no"
            f['msg'] = msg = """Es gab viel zu wenig Rum-Trauben-Nuss-Schokolade
auf der letzten Akademie, das geht so nicht.

LG Emilia
"""
            self.submit(f)

            sent = self.fetch_mail_content(0)
            receipt = self.fetch_mail_content(1)

            self.assertIn(msg, sent)
            self.assertIn("Emilia Eventis", sent)
            self.assertIn(msg, receipt)
            self.assertIn(subject, receipt)
            self.assertIn("Anonym: Nein", receipt)

            f['anonymous'] = "yes"
            f['msg'] = msg_anonymous = "\n".join(msg.split("\n")[:-2])
            self.submit(f)

            sent_anonymous = self.fetch_mail_content(0)
            receipt_anonymous = self.fetch_mail_content(1)

            self.assertIn(msg_anonymous, sent_anonymous)
            self.assertNotIn("Emmy", sent_anonymous)
            self.assertNotIn("Emilia", sent_anonymous)
            self.assertIn(msg_anonymous, receipt_anonymous)
            self.assertIn(subject, receipt_anonymous)
            self.assertIn("Emilia", receipt_anonymous)
            self.assertIn("Anonym: Ja", receipt_anonymous)
            self.assertIn(
                "Die Empfänger können auf deine Nachricht antworten",
                receipt_anonymous,
            )

            if result := re.search("Geheimnis: (?P<secret>.+)\n", sent_anonymous):
                message_id, key = models_core.AnonymousMessageData.parse_secret(
                    result['secret']
                )
            else:
                self.fail("Failed to extract secret.")

        with self.switch_user("inga"):
            self.get("/core/contact/reply")
            f = self.response.forms['replyform']
            self.submit(f, check_notification=False, check_mandatory_filled=False)
            self.assertValidationError('secret', "Darf nicht leer sein.")
            self.assertValidationError('reply_message', "Darf nicht leer sein.")

            f['reply_message'] = reply_msg = "Wir kaufen mehr, versprochen!"
            f['secret'] = "$&()"
            self.submit(f, check_notification=False)
            self.assertValidationError('secret', "Ungültige Base64 Zeichenkette.")

            f['secret'] = "abcd"
            self.submit(f, check_notification=False)
            self.assertValidationError('secret', "Falsches Format.")

            f['secret'] = "a" * 16 + key
            self.submit(f, check_notification=False)
            self.assertValidationError('secret', "Ungültiges Geheimnis.")

            f['secret'] = message_id + "a" * (len(key) - 1) + key[-1]
            self.submit(f, check_notification=False)
            self.assertValidationError('secret', "Ungültiges Geheimnis.")

            f['secret'] = message_id + key
            self.submit(f)

            reply = self.fetch_mail_content(0)
            reply_receipt = self.fetch_mail_content(1)

            self.assertIn(reply_msg, reply)
            self.assertIn(subject, reply)
            self.assertIn("Emilia", reply)
            self.assertIn(
                "Zu diesem Zwecke wurde die Anonymität deiner Nachricht"
                " __nicht__ aufgehoben.",
                reply,
            )
            self.assertNotIn("Emmy", reply_receipt)
            self.assertNotIn("Emilia", reply_receipt)
            self.assertIn(reply_msg, reply_receipt)
            self.assertIn(subject, reply_receipt)

            # Rotate message id and encryption key:
            self.get(f"/core/contact/rotate?secret={message_id + key}")

            # Extract new secrets.
            rotate_notice = self.fetch_mail_content()
            if result := re.search("Geheimnis: (?P<secret>.+)\n", rotate_notice):
                new_message_id, new_key = models_core.AnonymousMessageData.parse_secret(
                    result['secret']
                )
            else:
                self.fail("Failed to extract secret.")

            # Test retrieval.
            with self.assertRaises(KeyError):
                self.core.get_anonymous_message(self.key, message_id)
            message = self.core.get_anonymous_message(self.key, new_message_id)

            # Test decryption.
            with self.assertRaises(CryptographyError):
                message.decrypt(key)
            message.decrypt(new_key)

            # Test reply.
            f['secret'] = new_message_id + new_key
            self.submit(f)

            log_expectation = [
                {
                    'code': const.CoreLogCodes.send_anonymous_message,
                    'change_note': list(self.conf["CONTACT_ADDRESSES"])[-1],
                    'submitted_by': None,
                },
                {
                    'code': const.CoreLogCodes.reply_to_anonymous_message,
                    'change_note': list(self.conf["CONTACT_ADDRESSES"])[-1],
                    'submitted_by': self.user['id'],
                },
                {
                    'code': const.CoreLogCodes.rotate_anonymous_message,
                    'change_note': list(self.conf["CONTACT_ADDRESSES"])[-1],
                    'submitted_by': self.user['id'],
                },
                {
                    'code': const.CoreLogCodes.reply_to_anonymous_message,
                    'change_note': list(self.conf["CONTACT_ADDRESSES"])[-1],
                    'submitted_by': self.user['id'],
                },
            ]
        with self.switch_user('vera'):
            self.assertLogEqual(
                log_expectation,
                realm="core",
                offset=len(self.get_sample_data('core.log')),
            )

    @as_users("vera", "nina")
    def test_defect_email_overview(self) -> None:
        self.traverse({'description': 'Defekte Email-Adressen'})
        self.assertTitle("Defekte Email-Adressen")
        self.assertNonPresence("anton@example.cde")
        self.assertPresence("berta@example.cde")
        self.assertPresence("new-berta@example.cde")
        self.assertNonPresence("charly@example.cde")
        self.assertNonPresence("Totale Verstopfung")

        f = self.response.forms['setemailstatusform']
        f['address'] = 'charly@example.cde'
        f['notes'] = 'Totale Verstopfung'
        self.submit(f)
        self.assertTitle("Defekte Email-Adressen")
        self.assertPresence("charly@example.cde")
        self.assertPresence("Totale Verstopfung")

        self.traverse({'description': 'Bearbeiten', 'index': 1})
        f = self.response.forms['setemailstatusform']
        f['notes'] = 'Gesperrt wegen Entstehung eines schwarzen Lochs'
        self.submit(f)
        self.assertTitle("Defekte Email-Adressen")
        self.assertPresence("charly@example.cde")
        self.assertNonPresence("Totale Verstopfung")
        self.assertPresence("Gesperrt wegen Entstehung eines schwarzen Lochs")

        formid = f'deleteemailstatus{get_hash(b"charly@example.cde")}'
        f = self.response.forms[formid]
        self.submit(f)
        self.assertTitle("Defekte Email-Adressen")
        self.assertNonPresence("charly@example.cde")
        self.assertNonPresence("Gesperrt wegen Entstehung eines schwarzen Lochs")

    @as_users("vera", "nina")
    def test_defect_email_profile(self) -> None:
        self.traverse(
            {'description': 'Mailinglisten'},
            {'description': 'Accounts verwalten'},
            {'description': r'Alle \(nicht-archivierten\) Account'},
            {'description': 'DB-10-8'},
        )
        self.assertTitle('Janis Jalapeño')
        self.assertNonPresence('defekte Email-Adresse')
        self.assertPresence('Als defekt markieren')

        self.traverse({'description': 'Als defekt markieren'})
        self.assertTitle("Defekte Email-Adressen")
        self.assertNonPresence("janis@example.cde")

        f = self.response.forms['setemailstatusform']
        self.submit(f)
        self.assertPresence("janis@example.cde")

        self.traverse(
            {'description': 'Mailinglisten'},
            {'description': 'Accounts verwalten'},
            {'description': r'Alle \(nicht-archivierten\) Account'},
            {'description': 'DB-10-8'},
        )
        self.assertTitle('Janis Jalapeño')
        self.assertPresence('defekte Email-Adresse')
        self.assertNonPresence('Als defekt markieren')

    def test_defect_email_nosend(self) -> None:
        user = USER_DICT["berta"]
        self.get('/')
        self.traverse({'description': 'Passwort zurücksetzen'})
        f = self.response.forms['passwordresetform']
        f['email'] = user['username']
        self.submit(f)
        with self.assertRaises(IndexError):
            # no email for Berta
            self.fetch_mail_content()

    @as_users("anton")
    def test_persona_admin_notes(self) -> None:
        # Regression test for #4823.
        self.admin_view_profile("berta")
        self.assertNonPresence("Admin-Notizen Test!")
        self.traverse("Bearbeiten")
        f = self.response.forms["changedataform"]
        # check that existing notes are prefilled...
        self.assertEqual(f["notes"].value, "Beispielhaft, Besser, Baum.")
        f["notes"] = "Test!"
        self.submit(f)
        self.assertPresence("Admin-Notizen Test!")
