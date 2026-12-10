"""Friendly error pages. Every handler renders the same error.html."""
from flask import render_template
from flask_wtf.csrf import CSRFError


def _page(code: int, title: str, message: str):
    return render_template("error.html", code=code, title=title, message=message), code


def register_error_handlers(app) -> None:
    @app.errorhandler(400)
    def bad_request(e):
        return _page(400, "Request not understood", "That request could not be read. Go back and try again.")

    @app.errorhandler(CSRFError)
    def csrf_failed(e):
        return _page(400, "Form expired", "This form expired. Go back, refresh and try again.")

    @app.errorhandler(403)
    def forbidden(e):
        return _page(403, "Not available", "This page isn't available for your account.")

    @app.errorhandler(404)
    def not_found(e):
        return _page(404, "Page not found", "There is no page at this address.")

    @app.errorhandler(413)
    def too_large(e):
        return _page(413, "File too large", "File too large (max 2 MB).")

    @app.errorhandler(500)
    def server_error(e):
        return _page(500, "Something went wrong", "Something went wrong on our side. Try again, or phone the counter.")
