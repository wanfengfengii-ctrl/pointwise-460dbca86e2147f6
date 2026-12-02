import os


POLICIES = ('locked', 'demonstration')
DEFAULT_POLICY = 'demonstration'


def cover_policy():
    """The single cover policy published by the whole workshop."""
    value = os.environ.get('PRINTSHOP_COVER_POLICY', DEFAULT_POLICY)
    return value if value in POLICIES else DEFAULT_POLICY
