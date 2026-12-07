import os

# Never hand a band to this host's remote reader from a test (#437): the tests load
# this host's .env, which names one, and load_dotenv does not override a variable
# already set.
os.environ["REMOTE_RUNNER"] = ""

# Nor ask this host's AgentDeck for a heavy slot (#523): the same .env names it, and a
# full run queued as an AgentDeck job already holds the slot, so a read under
# heavy_slot waited on its own job until the queue stopped it. A test that wants the
# deck sets these itself with monkeypatch.
os.environ["AGENTDECK_URL"] = ""
os.environ["AGENTDECK_API_URL"] = ""


# The graphics card's lock and the singer's song locks (#510) live under the home; a test
# must not take or wait for the host's real ones.
import tempfile as _tempfile
_locks = _tempfile.mkdtemp(prefix="choir-test-locks-")
os.environ["GPU_CARD_LOCK"] = os.path.join(_locks, "card.lock")
os.environ["SING_STATE_DIR"] = os.path.join(_locks, "sing")
