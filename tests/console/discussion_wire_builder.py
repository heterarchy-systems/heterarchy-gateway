"""Discussion JSON bodies with exactly the keys that Orchestration sends.

Every wire field is present, except the ones Orchestration leaves out when they are empty:
seats ``c``/``d``/``e``, ``attachedSkills`` on a seat, ``round1Mode`` and ``origin``.
"""

from app.shared.types.base_types import JsonObject


def seat_wire(*, model_id: str, provider: str, effect: str = "high") -> JsonObject:
    """Return one named model seat without skills or an assistant."""
    return {
        "id": model_id,
        "label": model_id,
        "provider": provider,
        "modelId": model_id,
        "effect": effect,
        "assistantCount": 0,
        "assistant": None,
    }


def triad_models_wire() -> JsonObject:
    """Return the three required model seats."""
    return {
        "a": seat_wire(model_id="gpt-6.2-sol", provider="codex", effect="xhigh"),
        "moderator": seat_wire(model_id="gpt-6.2-astra", provider="codex"),
        "b": seat_wire(model_id="gemini-4-hydrogen", provider="agy"),
    }


def session_wire(*, session_id: str) -> JsonObject:
    """Return a running session without turns; callers overwrite the fields they test."""
    return {
        "sessionId": session_id,
        "requestId": f"req-{session_id}",
        "title": "Macro Rate Path",
        "goal": "Analyze rate path under persistent inflation",
        "presetId": "standard-debate",
        "harnessVersion": "2026.11.2",
        "status": "running",
        "workspaceId": None,
        "workspaceName": None,
        "workspacePath": None,
        "models": triad_models_wire(),
        "attachedSkills": [],
        "imagePaths": [],
        "enableWebSearch": True,
        "enableUiMockups": False,
        "contextPreset": "standard",
        "roundCounter": 1,
        "maxRounds": 4,
        "steps": [],
        "activeStep": None,
        "activeSteps": [],
        "personas": {"a": None, "moderator": None, "b": None},
        "parentSessionId": None,
        "forkedFromTurnSeq": None,
        "branchLabel": None,
        "quotaExhaustedRole": None,
        "participantFailures": [],
        "specRevision": 0,
        "spec": None,
        "currentPhase": None,
        "currentBaseline": None,
        "budget": None,
        "issues": [],
        "phasePlans": [],
        "resolutionDrafts": [],
        "finalStances": [],
        "outcomeAxes": None,
        "pauseReason": None,
        "turnAttributions": [],
        "stepAttributions": [],
        "assistantReceipts": [],
        "epochArchives": [],
        "adrReceipt": None,
        "epochCompletions": [],
        "latestCompletion": None,
        "pendingExtension": None,
        "lastInterventionReceipt": None,
        "planHistory": [],
        "turns": [],
        "compactions": [],
        "liveEvents": [],
        "unavailableMessage": None,
        "stoppedByUser": False,
        "pendingInterventionsCount": 0,
        "favorite": False,
        "revision": 1,
        "startedAtMs": 1_764_374_400_000,
        "stepStartedAtMs": None,
        "createdAtMs": 1_764_374_400_000,
        "updatedAtMs": 1_764_374_400_000,
    }


def summary_wire(*, session_id: str) -> JsonObject:
    """Return one completed session as GET /v1/discussions lists it."""
    return {
        "sessionId": session_id,
        "title": "Macro Rate Path",
        "goal": "Analyze rate path under persistent inflation",
        "presetId": "standard-debate",
        "status": "completed",
        "workspaceId": None,
        "workspaceName": None,
        "workspacePath": None,
        "models": triad_models_wire(),
        "attachedSkills": [],
        "roundCounter": 1,
        "maxRounds": 4,
        "turnCount": 2,
        "parentSessionId": None,
        "forkedFromTurnSeq": None,
        "branchLabel": None,
        "unavailableMessage": None,
        "stoppedByUser": False,
        "favorite": False,
        "latestCompletion": None,
        "pendingExtension": None,
        "planCount": 0,
        "specRevision": 0,
        "participantCount": 3,
        "currentPhase": None,
        "pauseReason": None,
        "protocolId": None,
        "contextPreset": "standard",
        "revision": 2,
        "startedAtMs": 1_764_374_400_000,
        "stepStartedAtMs": None,
        "createdAtMs": 1_764_374_400_000,
        "updatedAtMs": 1_764_374_400_000,
    }


def harness_wire() -> JsonObject:
    """Return the discussion harness as GET /v1/discussion-harness sends it."""
    return {
        "schemaVersion": 2,
        "harnessId": "heterarchy-discussion",
        "version": "2026.12.1",
        "activePresetId": "standard-debate",
        "presets": [
            {
                "id": "standard-debate",
                "displayName": "Standard Debate",
                "description": "Standard debate preset",
                "defaultMaxRounds": 4,
            }
        ],
        "defaultMaxRounds": 4,
        "system": {
            "participantPreamble": "read-only",
            "untrustedTurnsGuard": "untrusted",
            "citationHarness": "cite",
            "injectedSteeringPrefix": "steer",
            "debaterConstitution": "debater",
            "moderatorConstitution": "moderator",
            "assistantConstitution": "assistant",
        },
        "convergenceGate": {
            "concludedTag": "CONCLUDED",
            "continueTag": "CONTINUE_ROUND",
            "gateInstructionTemplate": "ROUND {current_round}/{max_rounds}",
            "finalSynthesisInstruction": "final",
        },
        "initialSteps": [
            {
                "stepIndex": 0,
                "round": 1,
                "role": "a",
                "opening": True,
                "convergenceGate": False,
                "blindParallel": True,
                "shortLabel": "A1",
                "title": "Opening",
                "instruction": "Propose",
            }
        ],
        "adaptiveRoundSteps": [
            {
                "role": "moderator",
                "convergenceGate": True,
                "shortLabel": "Gate",
                "title": "Gate",
                "finalShortLabel": "Final",
                "finalTitle": "Final",
                "instruction": "Decide",
            }
        ],
        "humanFollowupSteps": [
            {
                "role": "moderator",
                "convergenceGate": True,
                "shortLabel": "Followup",
                "title": "Followup",
                "instruction": "Summarize",
            }
        ],
        "injectedSteeringStep": {
            "role": "moderator",
            "shortLabel": "Steer",
            "title": "Steer",
            "instruction": "Return",
        },
        "contextBudgets": {
            "standard": {
                "promptTokens": 80_000,
                "promptBytes": 240_000,
                "perSeatSkillTokens": 12_000,
                "sessionUniqueSkillTokens": 32_000,
            },
            "deep": {
                "promptTokens": 200_000,
                "promptBytes": 600_000,
                "perSeatSkillTokens": 24_000,
                "sessionUniqueSkillTokens": 64_000,
            },
            "perSkillCapTokens": 16_000,
            "maxAttachedSkills": 32,
        },
    }
