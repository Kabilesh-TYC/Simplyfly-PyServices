"""PyServices' own login (plan-pyservices-login, B104), kept apart from ``core`` and the feature modules.

Used only when ``AUTH_SOURCE=local``: ``main.create_app`` mounts ``router`` at ``/api/v1/accounts`` then, and
``core/admin_directory.py`` takes the admin directory from here. With ``AUTH_SOURCE=node`` nothing in this package is
mounted or read, and its tables stay untouched.

The endpoints copy Node's login contract (same paths under the prefix, bodies, status codes, cookie and encrypted
``data``), so SimplyFly's frontend signs in here by pointing ``VITE_API_URL`` at ``/api/v1/accounts``.
"""
