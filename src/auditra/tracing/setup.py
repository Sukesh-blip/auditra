"""Tracing: OpenTelemetry into Application Insights. init() once at process start; no-op without a connection
string or with AUDITRA_TRACING=off."""
import os
import pathlib

from opentelemetry import trace

_done = False
_enabled = False


def init():
    global _done, _enabled
    if _done:
        return trace.get_tracer("auditra")
    from dotenv import load_dotenv
    load_dotenv(pathlib.Path(__file__).resolve().parents[3] / ".env")
    if os.environ.get("AUDITRA_TRACING", "on") != "off" and os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        from azure.monitor.opentelemetry import configure_azure_monitor
        configure_azure_monitor(logger_name="auditra")
        _enabled = True
    _done = True
    return trace.get_tracer("auditra")


def instrument(app):
    """Request spans for the FastAPI app (only when tracing is on)."""
    if _enabled:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app)


def tracer():
    return trace.get_tracer("auditra")


def flush():
    p = trace.get_tracer_provider()
    if hasattr(p, "force_flush"):
        p.force_flush()
