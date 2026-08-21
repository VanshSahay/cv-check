"""OTP extraction from the real CyberVidya email format."""

from cybervidya_checker.email_reader import _strip_html, extract_otp


def test_real_mail_format():
    text = (
        "KIET- Cyber Vidya Login OTP\n"
        "\n"
        "Dear Student,\n"
        "Enter the following code on the sign-in page.\n"
        "\n"
        "746880\n"
        "\n"
        "This OTP is valid for 10 minutes."
    )
    assert extract_otp(text) == "746880"


def test_html_body_tag_stripping():
    html = "<html><body><h2>Login OTP</h2><p>Enter the code: <b>123456</b></p></body></html>"
    assert extract_otp(_strip_html(html)) == "123456"


def test_prefers_code_near_otp_keyword_over_other_numbers():
    text = "Your OTP is 123456 and your reference number is 999999."
    assert extract_otp(text) == "123456"


def test_ignores_dates_phone_numbers():
    assert extract_otp("Expires 12/03/2026. Contact +91-9876543210.") is None


def test_leading_zero_code_kept():
    assert extract_otp("OTP: 045678") == "045678"
