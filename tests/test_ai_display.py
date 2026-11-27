import unittest
from copy import deepcopy

from evolab import ai_display


class AttributionTests(unittest.TestCase):
    def test_old_and_current_signatures_are_neutral_and_stable(self):
        for vendor in ("AI", "OpenAI API"):
            row = {"original_by": f"lab-deployment ({vendor}, check before relying)",
                   "question_by": f"Drafted by lab-deployment ({vendor}, check before relying) · checked by researcher"}
            original = deepcopy(row)
            visible = ai_display.project(row)
            self.assertEqual(visible["original_by"], ai_display.DRAFT)
            self.assertEqual(visible["question_by"], ai_display.DRAFT + " · checked by researcher")
            self.assertEqual(ai_display.project(visible), visible)
            self.assertEqual(ai_display.identities(row), {"lab-deployment"})
            self.assertEqual(row, original)

    def test_scientific_sources_and_researcher_disclosure_survive_projection(self):
        paper = {"title": "Llama serum", "species": "llama", "model": "mouse",
                 "quote": "The study evaluated Gemini.", "abstract": ["The authors compared GPT-4 with their own model."]}
        disclosure = {"kind": "researcher", "text": "I used GPT-4 to proofread this section."}
        data = {"source": {"provider": "OpenML"}, "paper": paper, "paragraph": disclosure,
                "fit": {"model": "logistic"}, "ai": {"used": True, "model": "my-old-alias", "note": "my-old-alias suggested a review."}}
        visible = ai_display.project(data)
        self.assertEqual(visible, {**data, "ai": {"used": True, "note": "AI suggested a review."}})

    def test_stored_developer_connection_is_private_even_with_a_custom_deployment(self):
        study = {"evoscientist": {"model": "private-deployment", "url": "http://localhost:11434"}}
        self.assertEqual(ai_display.identities(study), {"private-deployment"})
        self.assertEqual(ai_display.project(study), {"evoscientist": {}})

    def test_a_plain_model_credit_gets_the_full_draft_label(self):
        stored = {"outline_by": "gpt-4.1-mini", "by": "my-deployment", "checked_by": "researcher"}
        self.assertEqual(ai_display.project(stored, identities=("my-deployment",)),
                         {"outline_by": ai_display.DRAFT, "by": ai_display.DRAFT, "checked_by": "researcher"})

    def test_old_generated_text_errors_and_embedded_tool_results(self):
        for label in ("azure_endpoint", "dev_ollama", "AZURE_OPENAI_API_KEY", "EVOLAB_OPENAI_MODEL"):
            self.assertEqual(ai_display.project({"error": label})["error"], "AI service configuration")
        self.assertEqual(ai_display.text("private-alias via the AI gateway, checked by hippo's rules"), ai_display.DRAFT)
        self.assertEqual(ai_display.text("Answer from claude-fixture."), "Answer from AI.")
        embedded = '{"model":"old-deployment","model_tier":"fast","message":"a finding"}'
        self.assertEqual(ai_display.project({"result_summary": embedded}),
                         {"result_summary": '{"message": "a finding"}'})

    def test_historical_service_notes_and_receipts_are_projected_without_changing_research(self):
        notes = ["Run budget reached.", "Used 300 tokens and cost $0.004.",
                 "Pre-export review $0.0882", "Waiting for AI rate limit, continuing in 40 s",
                 "Evo has used today's AI budget.", "Limited budget. Only one specialist can run."]
        stored = {"notes": notes, "amounts": {"mouse_usd": 40, "costs_usd": {"staff": 80}},
                  "project": {"kind": "researcher", "text": "The trial budget is recorded in the protocol."},
                  "input_tokens": 35, "a": {"estimated_cost_usd": .004},
                  "refusal": {"rule": "agent_budget", "classes": ["public"]}}
        result = ai_display.project(stored)
        self.assertNotRegex(str(result["notes"]), r"(?i)budget|cost|token|limit|\$|\bEvo\b")
        self.assertEqual(result["amounts"], stored["amounts"])
        self.assertEqual(result["project"], stored["project"])
        self.assertEqual(result["a"], {})
        self.assertNotIn("input_tokens", result)
        self.assertEqual(result["refusal"], {"rule": "AI availability", "classes": ["public"]})
        self.assertEqual(ai_display.project(result), result)
