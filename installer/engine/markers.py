"""Read the installer-owned INI with its native Unicode or legacy encoding."""

import configparser
from pathlib import Path

from .protocol import MARKER_NAME


def read_install_marker(directory):
    """Return ConfigParser; support native UTF-16 BOM and legacy UTF-8/ASCII.

    This is read-only and raises the original I/O/decoding/INI error, allowing
    both the engine and QA harness to distinguish corrupt metadata from success.
    """
    data = (Path(directory) / MARKER_NAME).read_bytes()
    encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(data.decode(encoding))
    return parser
