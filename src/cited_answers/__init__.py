"""cited-answers: answers from a set of documents in which every sentence quotes the passage it rests on, checked in code."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("cited-answers")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0.0.0"
