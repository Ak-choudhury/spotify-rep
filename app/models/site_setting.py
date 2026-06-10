from app.extensions import db


class SiteSetting(db.Model):
    """Generic server-side key/value store for admin-set global settings."""
    __tablename__ = 'site_setting'
    key   = db.Column(db.String(100), primary_key=True)
    value = db.Column(db.Text, nullable=True)

    @staticmethod
    def get(key, default=None):
        row = SiteSetting.query.get(key)
        return row.value if row else default

    @staticmethod
    def set(key, value):
        row = SiteSetting.query.get(key)
        if row:
            row.value = value
        else:
            db.session.add(SiteSetting(key=key, value=value))
        db.session.commit()
