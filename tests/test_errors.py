"""Every error page shows its own title and message (all use error.html)."""
import io

from conftest import BRONZE_LOGIN, STAFF_LOGIN, login


def page(resp):
    return resp.get_data(as_text=True)


def test_404_page(client):
    resp = client.get("/no-such-page")
    assert resp.status_code == 404
    assert "Page not found" in page(resp) and "There is no page at this address." in page(resp)


def test_403_page(client):
    login(client, *BRONZE_LOGIN)
    resp = client.get("/staff")
    assert resp.status_code == 403
    assert "Not available" in page(resp) and "This page isn&#39;t available for your account." in page(resp)


def test_400_page(client):
    login(client, *STAFF_LOGIN)
    resp = client.post("/staff/uploads/1/confirm", data={"mode": "platinum", "seen_version": "1"})
    assert resp.status_code == 400
    assert "Request not understood" in page(resp)
    assert "That request could not be read. Go back and try again." in page(resp)


def test_413_page(make_app):
    client = make_app(MAX_CONTENT_LENGTH=1024).test_client()
    login(client, *STAFF_LOGIN)
    resp = client.post("/staff/upload", data={"file": (io.BytesIO(b"x" * 4096), "big.csv"), "mode": "merge"},
                       content_type="multipart/form-data")
    assert resp.status_code == 413
    assert "File too large" in page(resp) and "File too large (max 2 MB)." in page(resp)


def test_csrf_failure_page(make_app):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    resp = client.post("/login", data={"email": STAFF_LOGIN[0], "password": STAFF_LOGIN[1]})
    assert resp.status_code == 400
    assert "Form expired" in page(resp) and "This form expired. Go back, refresh and try again." in page(resp)


def test_500_page_hides_the_details(make_app):
    app = make_app(PROPAGATE_EXCEPTIONS=False)

    @app.get("/_boom")
    def boom():
        raise RuntimeError("secret internal detail")

    resp = app.test_client().get("/_boom")
    assert resp.status_code == 500
    text = page(resp)
    assert "Something went wrong" in text
    assert "Try again, or phone the counter." in text
    assert "secret internal detail" not in text and "RuntimeError" not in text
