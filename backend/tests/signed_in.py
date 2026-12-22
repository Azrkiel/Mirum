"""The headers of a person signed in with ChatGPT, for offline API tests. No account and no service is behind them."""
from generation_provider import MODEL_HEADER, SESSION_HEADER, ChatGPTSelection

SESSION = 's' * 43
MODEL = 'fixture-model'
SELECTION = ChatGPTSelection(model=MODEL, session=SESSION)
SIGNED_IN = {SESSION_HEADER: SESSION, MODEL_HEADER: MODEL}
