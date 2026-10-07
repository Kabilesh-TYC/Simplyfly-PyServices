"""setup_logging routes uvicorn's error logger through the JSON formatter (PRD database §10.1, B21)."""

import logging

from pyservices.core.logging import JsonFormatter, setup_logging


def test_uvicorn_errors_go_through_the_json_formatter():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    names = ("uvicorn", "uvicorn.error")
    saved_uvicorn = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).propagate) for name in names}
    try:
        logging.getLogger("uvicorn").addHandler(logging.StreamHandler())
        logging.getLogger("uvicorn").propagate = False
        setup_logging()
        for name in names:
            assert logging.getLogger(name).handlers == [] and logging.getLogger(name).propagate
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
    finally:
        root.handlers[:], level = saved[0], saved[1]
        root.setLevel(level)
        for name, (handlers, propagate) in saved_uvicorn.items():
            logging.getLogger(name).handlers[:] = handlers
            logging.getLogger(name).propagate = propagate
