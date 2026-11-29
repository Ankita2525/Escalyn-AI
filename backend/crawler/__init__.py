"""Escalyn crawler (Phase 8B): an isolated web fetcher and its egress-filtering proxy.

This package imports nothing from `app`: the crawler and the proxy run without database
credentials, application secrets or customer tokens. Network rules live in `netpolicy`; URL rules
in `urls`. Both are enforced again at the proxy, which is the only container with a route out.
"""
