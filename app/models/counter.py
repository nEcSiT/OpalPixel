"""
Atomic sequential counter model for invoice, receipt, and customer numbering.
"""

import mongoengine as me


class Counter(me.Document):
    """Named atomic sequence counter stored in MongoDB."""

    meta = {"collection": "counters"}

    key = me.StringField(primary_key=True)  # e.g. "invoice-26", "receipt-26", "customer"
    seq = me.IntField(default=0)

    def __repr__(self) -> str:
        return f"<Counter {self.key}={self.seq}>"
