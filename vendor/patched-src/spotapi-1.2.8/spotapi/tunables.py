"""spotdl-get patch: runtime tunables shared with the spotdl-get wrapper.

DEADLINE: epoch seconds after which spotapi HTTP requests stop retrying (or None).
HTTP_TIMEOUT: per-request timeout in seconds.
HTTP_TRIES: minimum number of attempts per request.
"""

DEADLINE = None
HTTP_TIMEOUT = 20
HTTP_TRIES = 3
