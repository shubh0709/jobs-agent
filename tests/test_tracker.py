from datetime import UTC, datetime

from agent.extract import MailFacts
from agent.schemas import Email
from agent.tracker import (
    company_key,
    is_person,
    merge_applications,
    merge_contacts,
)

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


def at(day, hour=9):
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def mail(n, day, sender="Asha Rao <asha@acme.com>", thread="t1", body="", sent=False):
    return Email(
        id=f"m{n}",
        thread_id=thread,
        sender=sender,
        subject=f"Subject {n}",
        body_preview=body,
        label_ids=["SENT"] if sent else [],
        received_at=at(day),
    )


def facts(kind, company="Acme", **more):
    return MailFacts(is_hiring_related=True, kind=kind, company=company, **more)


def apps(pairs, sent=(), existing=None, now=NOW):
    return merge_applications(existing or {}, pairs, list(sent), now)


def test_company_names_that_differ_only_in_form_share_a_key():
    assert company_key("Acme Technologies Pvt. Ltd.") == company_key("ACME") == "acme"
    assert company_key("J.P. Morgan") == company_key("JPMorganChase")


def test_a_name_made_only_of_generic_words_keeps_them():
    assert company_key("Software Solutions") == "softwaresolutions"


def test_emails_about_one_company_become_one_application_with_history():
    result = apps(
        [
            (mail(1, 3), facts("outreach", role="Backend Engineer")),
            (mail(2, 6), facts("interview", company="Acme Pvt Ltd")),
        ]
    )
    assert list(result) == ["acme"]
    app = result["acme"]
    assert app["company"] == "Acme"
    assert app["stage"] == "interview"
    assert app["roles"] == ["Backend Engineer"]
    assert [e["kind"] for e in app["events"]] == ["outreach", "interview"]


def test_events_are_ordered_by_time_whatever_order_they_arrive_in():
    result = apps([(mail(2, 6), facts("interview")), (mail(1, 3), facts("outreach"))])
    assert [e["email_id"] for e in result["acme"]["events"]] == ["m1", "m2"]


def test_mail_that_is_not_hiring_related_or_names_no_company_is_ignored():
    result = apps(
        [
            (mail(1, 3), MailFacts(is_hiring_related=False, company="Acme")),
            (mail(2, 3), facts("outreach", company="  ")),
        ]
    )
    assert result == {}


def test_a_later_minor_mail_does_not_move_the_stage_backwards():
    result = apps(
        [
            (mail(1, 3), facts("interview")),
            (mail(2, 5), facts("application_received")),
            (mail(3, 6), facts("other")),
        ]
    )
    assert result["acme"]["stage"] == "interview"


def test_a_rejection_closes_the_application():
    result = apps([(mail(1, 3), facts("interview")), (mail(2, 5), facts("rejection"))])
    app = result["acme"]
    assert app["stage"] == "rejection"
    assert app["waiting_on"] == "nobody"
    assert app["follow_up_due"] is False
    assert app["reply_needed"] is False


def test_a_real_step_after_a_rejection_reopens_it():
    result = apps([(mail(1, 3), facts("rejection")), (mail(2, 8), facts("interview"))])
    assert result["acme"]["stage"] == "interview"


def test_a_question_i_have_not_answered_means_my_reply_is_needed():
    result = apps([(mail(1, 13), facts("interview", needs_my_reply=True))])
    app = result["acme"]
    assert app["waiting_on"] == "me"
    assert app["reply_needed"] is True
    assert app["follow_up_due"] is False


def test_after_i_reply_they_are_the_ones_i_am_waiting_on():
    pairs = [(mail(1, 5), facts("interview", needs_my_reply=True))]
    result = apps(pairs, sent=[mail(9, 6, sent=True)])
    app = result["acme"]
    assert app["waiting_on"] == "them"
    assert app["reply_needed"] is False
    assert app["last_outbound_at"] == at(6).isoformat()


def test_a_reply_in_another_thread_does_not_count():
    pairs = [(mail(1, 13), facts("interview", needs_my_reply=True))]
    result = apps(pairs, sent=[mail(9, 13, thread="other", sent=True)])
    assert result["acme"]["waiting_on"] == "me"


def test_three_quiet_days_while_waiting_on_them_means_follow_up_is_due():
    quiet = apps([(mail(1, 11), facts("application_received"))])["acme"]
    assert (quiet["quiet_days"], quiet["follow_up_due"]) == (3, True)
    fresh = apps([(mail(1, 12), facts("application_received"))])["acme"]
    assert (fresh["quiet_days"], fresh["follow_up_due"]) == (2, False)


def test_quiet_days_count_from_my_own_last_reply_when_it_is_later():
    pairs = [(mail(1, 5), facts("interview"))]
    result = apps(pairs, sent=[mail(9, 13, sent=True)])
    assert result["acme"]["quiet_days"] == 1  # since my reply, not the 9 since theirs
    assert result["acme"]["follow_up_due"] is False


def test_an_offer_is_never_flagged_for_follow_up():
    assert apps([(mail(1, 2), facts("offer"))])["acme"]["follow_up_due"] is False


def test_new_mail_is_added_to_an_existing_application_without_duplicates():
    first = apps([(mail(1, 3), facts("outreach"))])
    second = apps(
        [(mail(1, 3), facts("outreach")), (mail(2, 9), facts("interview"))],
        existing=first,
    )
    assert [e["email_id"] for e in second["acme"]["events"]] == ["m1", "m2"]
    assert second["acme"]["stage"] == "interview"


def test_existing_applications_are_refreshed_as_time_passes():
    first = apps([(mail(1, 13), facts("application_received"))])
    assert first["acme"]["follow_up_due"] is False
    later = apps([], existing=first, now=datetime(2026, 11, 20, 12, 0, tzinfo=UTC))
    assert later["acme"]["quiet_days"] == 7
    assert later["acme"]["follow_up_due"] is True


def test_an_earlier_reply_is_remembered_when_no_new_sent_mail_is_passed():
    pairs = [(mail(1, 5), facts("interview", needs_my_reply=True))]
    first = apps(pairs, sent=[mail(9, 6, sent=True)])
    later = apps([], existing=first)
    assert later["acme"]["waiting_on"] == "them"


def test_agency_and_roles_are_collected_across_events():
    result = apps(
        [
            (mail(1, 3), facts("outreach", role="AI Engineer", via_agency="Curatal")),
            (
                mail(2, 4),
                facts("interview", role="Sr AI Engineer", event_date="2026-11-19"),
            ),
        ]
    )
    app = result["acme"]
    assert app["roles"] == ["AI Engineer", "Sr AI Engineer"]
    assert app["via_agency"] == ["Curatal"]
    assert app["next_event_date"] == "2026-11-19"


def test_people_are_told_apart_from_automated_senders():
    assert is_person(mail(1, 1, sender="Asha <asha.rao@acme.com>"))
    for automated in [
        "noreply@acme.com",
        "no-reply@acme.com",
        "careers@acme.com",
        "interview1@curatal.com",
        "eino.fa.sender@oraclecloud.com",
        "admin@hirepro.in",
    ]:
        assert not is_person(mail(1, 1, sender=automated)), automated


def test_a_person_becomes_a_contact_with_name_company_and_phone():
    pairs = [
        (
            mail(1, 3, body="Regards, Asha | +91 98765 43210"),
            facts("outreach", contact_name="Asha Rao", via_agency="Curatal"),
        )
    ]
    contacts = merge_contacts({}, pairs)
    assert contacts["asha@acme.com"] == {
        "email": "asha@acme.com",
        "name": "Asha Rao",
        "phones": ["9876543210"],
        "companies": ["Acme", "Curatal"],
        "type": "recruiter",
        "source": "gmail",
        "last_contact_at": at(3).isoformat(),
        "last_subject": "Subject 1",
    }


def test_automated_senders_and_non_hiring_mail_do_not_become_contacts():
    pairs = [
        (mail(1, 3, sender="noreply@acme.com"), facts("application_received")),
        (mail(2, 3), MailFacts(is_hiring_related=False)),
    ]
    assert merge_contacts({}, pairs) == {}


def test_a_contact_is_updated_not_duplicated_by_later_mail():
    first = merge_contacts(
        {}, [(mail(1, 3, body="Call 9876543210"), facts("outreach"))]
    )
    second = merge_contacts(
        first,
        [(mail(2, 8, body="New no 9123456780"), facts("interview", company="Beta"))],
    )
    contact = second["asha@acme.com"]
    assert contact["phones"] == ["9876543210", "9123456780"]
    assert contact["companies"] == ["Acme", "Beta"]
    assert contact["last_contact_at"] == at(8).isoformat()
    assert contact["name"] == "Asha Rao"


def test_ampersand_and_the_word_and_give_the_same_company():
    assert company_key("Taylor & Francis") == company_key("Taylor and Francis")


def test_shared_mailboxes_are_not_people():
    for shared in [
        "careers1@persistent.com",
        "fortive@fortive.com",
        "noreply-bnycareerspeople@people.example.com",
        "talent@acme.com",
        "hiring.team@acme.com",
    ]:
        assert not is_person(mail(1, 1, sender=shared)), shared


def test_an_interview_date_that_has_passed_puts_the_ball_in_their_court():
    pairs = [
        (mail(1, 9), facts("interview", needs_my_reply=True, event_date="2026-11-11"))
    ]
    app = apps(pairs)["acme"]
    assert app["waiting_on"] == "them"
    assert app["reply_needed"] is False
    assert app["quiet_days"] == 3  # counted from the interview on the 11th
    assert app["follow_up_due"] is True
    assert (app["last_event_date"], app["next_event_date"]) == ("2026-11-11", "")


def test_an_upcoming_interview_i_must_confirm_still_needs_my_reply():
    pairs = [
        (mail(1, 13), facts("interview", needs_my_reply=True, event_date="2026-11-16"))
    ]
    app = apps(pairs)["acme"]
    assert app["waiting_on"] == "me"
    assert app["next_event_date"] == "2026-11-16"


def test_their_mail_after_the_interview_takes_over_from_the_interview_date():
    pairs = [
        (mail(1, 9), facts("interview", event_date="2026-11-10")),
        (mail(2, 13), facts("other", needs_my_reply=True)),
    ]
    app = apps(pairs)["acme"]
    assert app["waiting_on"] == "me"
    assert app["quiet_days"] == 1


def test_a_date_the_model_wrote_badly_is_ignored():
    app = apps([(mail(1, 13), facts("interview", event_date="next Monday"))])["acme"]
    assert app["last_event_date"] == ""


def test_known_other_names_of_a_company_share_a_key():
    assert company_key("LTM") == company_key("LTMindtree") == company_key("LTIMindtree")
    assert company_key("JPMorgan Chase & Co.") == company_key("JPMorganChase")


def test_hiring_system_and_recruiting_mailboxes_are_not_people():
    for shared in [
        "citi@myworkday.com",
        "jpmorganchase.recruiting@jpmchase.com",
        "workingatbooking+autoreply@talent.icims.com",
        "bnycareerspeople@people.bny.com",
        "careers.india.randstad@randstad.in",
    ]:
        assert not is_person(mail(1, 1, sender=shared)), shared


def test_outreach_from_an_automated_sender_is_not_an_application():
    pairs = [(mail(1, 10, sender="alerts@jobs.acme.com"), facts("outreach"))]
    assert apps(pairs) == {}


def test_a_referral_notice_from_a_hiring_system_still_counts():
    email = mail(1, 10, sender="acme@myworkday.com")
    email.subject = "You have been referred to a job at Acme!"
    assert list(apps([(email, facts("outreach"))])) == ["acme"]


def test_a_record_with_only_logistics_mail_is_left_out():
    assert apps([(mail(1, 10), facts("other"))]) == {}


def test_mail_in_the_same_thread_joins_the_same_application():
    pairs = [
        (mail(1, 5, thread="q"), facts("outreach", company="Mastercard")),
        (mail(2, 6, thread="q"), facts("interview", company="Quess IT")),
    ]
    result = apps(pairs)
    assert list(result) == ["mastercard"]
    assert result["mastercard"]["stage"] == "interview"


def test_a_thread_known_from_an_earlier_run_keeps_its_application():
    first = apps([(mail(1, 5, thread="q"), facts("outreach", company="Mastercard"))])
    later = apps(
        [(mail(2, 6, thread="q"), facts("interview", company="Quess IT"))],
        existing=first,
    )
    assert list(later) == ["mastercard"]


def test_one_rejected_role_does_not_close_a_company_with_open_roles():
    pairs = [
        (mail(1, 3, thread="a"), facts("application_received", role="Engineer II")),
        (mail(2, 4, thread="b"), facts("application_received", role="Engineer III")),
        (mail(3, 9, thread="a"), facts("rejection", role="Engineer II")),
    ]
    app = apps(pairs)["acme"]
    assert app["stage"] == "application_received"
    assert app["role_stages"] == {
        "Engineer II": "rejection",
        "Engineer III": "application_received",
    }
    assert app["waiting_on"] == "them"


def test_the_company_is_rejected_when_every_role_is():
    pairs = [
        (mail(1, 3), facts("application_received", role="Engineer II")),
        (mail(2, 4), facts("application_received", role="Engineer III")),
        (mail(3, 9), facts("rejection", role="engineer ii")),
        (mail(4, 9), facts("rejection", role="Engineer III")),
    ]
    assert apps(pairs)["acme"]["stage"] == "rejection"


def test_a_rejection_that_names_no_role_closes_every_role():
    pairs = [
        (mail(1, 3), facts("application_received", role="Engineer II")),
        (mail(2, 4), facts("interview", role="Engineer III")),
        (mail(3, 9), facts("rejection")),
    ]
    assert apps(pairs)["acme"]["stage"] == "rejection"


def test_a_recruiter_i_have_not_answered_is_waiting_on_me():
    app = apps([(mail(1, 10), facts("outreach"))])["acme"]
    assert (app["waiting_on"], app["reply_needed"], app["follow_up_due"]) == (
        "me",
        True,
        False,
    )


def test_once_i_answer_a_recruiter_i_follow_up_after_three_quiet_days():
    pairs = [(mail(1, 8), facts("outreach"))]
    app = apps(pairs, sent=[mail(9, 10, sent=True)])["acme"]
    assert (app["waiting_on"], app["follow_up_due"]) == ("them", True)


def test_an_automated_mail_asks_for_action_only_for_an_interview_or_test():
    robot = "noreply@acme.com"
    invite = apps(
        [(mail(1, 13, sender=robot), facts("assessment", needs_my_reply=True))]
    )["acme"]
    assert invite["reply_needed"] is True
    notice = apps(
        [
            (
                mail(1, 13, sender=robot),
                facts("application_received", needs_my_reply=True),
            )
        ]
    )["acme"]
    assert notice["reply_needed"] is False


def test_after_three_quiet_weeks_a_record_is_stale_not_an_action():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    waiting = apps([(mail(1, 10), facts("application_received"))], now=now)["acme"]
    assert (waiting["stale"], waiting["follow_up_due"]) == (True, False)
    asked = apps([(mail(1, 10), facts("outreach"))], now=now)["acme"]
    assert (asked["stale"], asked["reply_needed"]) == (True, False)


def test_a_rejection_is_never_stale():
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    assert apps([(mail(1, 3), facts("rejection"))], now=now)["acme"]["stale"] is False


def subject_mail(n, day, subject, sender="noreply@acme.example", thread=None):
    email = mail(n, day, sender=sender, thread=thread or f"s{n}")
    email.subject = subject
    return email


def test_job_numbers_are_read_from_common_subject_formats():
    from agent.tracker import job_ref

    assert job_ref("Your job application status (Job number: 210780458)") == "210780458"
    assert (
        job_ref("We received your job application (Job Number: 210754767)")
        == "210754767"
    )
    assert job_ref("BNY Job Application Update - 82970 Senior Associate") == "82970"
    assert job_ref("Thanks for applying: Java Developer-26100116") == "26100116"
    assert job_ref("Application for JR338172") == "338172"
    assert job_ref("Interview scheduled on Wed, November 04, 10:00 AM - 11:00 AM") == ""
    assert job_ref("Interview for Backend Engineer") == ""


def test_a_rejection_is_tied_to_its_application_by_job_number_alone():
    pairs = [
        (
            subject_mail(1, 3, "We received your application (Job Number: 111111)"),
            facts("application_received", role="Engineer II"),
        ),
        (
            subject_mail(2, 3, "We received your application (Job Number: 222222)"),
            facts("application_received", role="Engineer III"),
        ),
        # The model read neither the company nor the role from the rejection.
        (
            subject_mail(3, 9, "Your job application status (Job number: 111111)"),
            facts("rejection", company=""),
        ),
    ]
    app = apps(pairs)["acme"]
    assert app["stage"] == "application_received"
    assert app["role_stages"] == {
        "Engineer II (job 111111)": "rejection",
        "Engineer III (job 222222)": "application_received",
    }


def test_two_applications_with_the_same_title_stay_separate_by_job_number():
    pairs = [
        (
            subject_mail(1, 3, "Received (Job Number: 111111)"),
            facts("application_received", role="Engineer II"),
        ),
        (
            subject_mail(2, 3, "Received (Job Number: 222222)"),
            facts("application_received", role="Engineer II"),
        ),
        (subject_mail(3, 9, "Status (Job number: 222222)"), facts("rejection")),
    ]
    assert apps(pairs)["acme"]["role_stages"] == {
        "Engineer II (job 111111)": "application_received",
        "Engineer II (job 222222)": "rejection",
    }


def test_a_job_number_nobody_has_seen_does_not_place_a_companyless_mail():
    pairs = [
        (
            subject_mail(1, 9, "Status (Job number: 999999)"),
            facts("rejection", company=""),
        )
    ]
    assert apps(pairs) == {}


def test_the_contact_name_comes_from_the_from_header_first():
    pairs = [(mail(1, 3), facts("outreach", contact_name="Prerak Jain"))]
    assert merge_contacts({}, pairs)["asha@acme.com"]["name"] == "Asha Rao"


def test_the_models_name_is_used_when_the_header_has_only_an_address():
    pairs = [
        (mail(1, 3, sender="asha@acme.com"), facts("outreach", contact_name="Asha R"))
    ]
    assert merge_contacts({}, pairs)["asha@acme.com"]["name"] == "Asha R"


def test_brackets_and_agency_for_client_wording_do_not_split_a_company():
    assert company_key("LTMindtree (LTM)") == company_key("LTM")
    assert company_key("Everpure (formerly Pure Storage)") == "everpure"
    assert company_key("Quess IT for Mastercard") == company_key("MasterCard")
