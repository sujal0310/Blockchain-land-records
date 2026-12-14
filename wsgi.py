"""Production WSGI entry point for PythonAnywhere, Gunicorn, and Waitress."""

from app import create_app

application = create_app()
app = application
