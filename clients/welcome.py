"""Welcome message shown at the top of the chat.

It is displayed by the UI only: it is not added to the conversation history, so it is
never sent to the model and costs no tokens. Draft wording, to be approved by FAIRsharing.
"""

WELCOME_MESSAGE = (
    "Hi! I'm FRED, the FAIRsharing Record Exploration and Discovery assistant. "
    "I help you discover and compare standards, databases, repositories and policies, "
    "and explore the relationships among them. Ask me a question in your own words, "
    "and I'll help you find answers using the FAIRsharing registry.\n\n"
    "Looking for guidance on how to use FAIRsharing? Try FIONA, who’s available on "
    "every page at [https://fairsharing.org/](https://fairsharing.org/).\n\n"
    "Both assistants are currently in beta, and we'd love your feedback at "
    "[contact@fairsharing.org](mailto:contact@fairsharing.org)."
)
