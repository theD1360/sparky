"""Models listing command for the Sparky CLI."""

import typer

from cli.common import logger
from services.model_catalog import list_available_models

app = typer.Typer(name="models", help="List models from the configured LLM providers")


@app.command()
def list_models():
    """List models available from the configured providers.

    Google GenAI models are listed when GOOGLE_API_KEY is set; models from an
    OpenAI-compatible endpoint (e.g. OmniRoute) when OPENAI_BASE_URL and
    OPENAI_API_KEY are set.
    """
    logger.info("\n🔍 Available models\n")

    models = list_available_models()
    for model in models:
        marker = " (default)" if model.get("is_default") else ""
        logger.info(f"✓ {model['id']}{marker}")
        if model.get("display_name") and model["display_name"] != model["id"]:
            logger.info(f"  {model['display_name']}")
        if model.get("description"):
            logger.info(f"  {model['description']}")
        logger.info()

    logger.info(f"Found {len(models)} models\n")
    logger.info("💡 Usage:")
    logger.info("   sparky generate 'your prompt' --model <id>\n")
