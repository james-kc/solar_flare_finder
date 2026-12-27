import os
import tempfile

# The web app opens its database when imported, so point it somewhere harmless first.
os.environ["SFF_DATABASE"] = os.path.join(tempfile.mkdtemp(), "web.db")
