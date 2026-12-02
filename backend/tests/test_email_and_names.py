import pytest
from pydantic import ValidationError

from app.schemas.auth import UserCreate
from app.services.email import _esc, _one_line


def test_email_text_is_html_escaped():
    assert _esc('<a href="http://evil">pay now</a>') == "&lt;a href=&quot;http://evil&quot;&gt;pay now&lt;/a&gt;"
    assert _esc(None) == ""


def test_subject_text_cannot_add_headers():
    assert "\n" not in _one_line("Org\r\nBcc: someone@example.com")


def test_registration_name_is_trimmed_and_cannot_be_blank():
    user = UserCreate(email="a@example.com", password="longenough1", name="  Asha  ")
    assert user.name == "Asha"
    with pytest.raises(ValidationError):
        UserCreate(email="a@example.com", password="longenough1", name="   ")
