from argos.academy import AcademyEngine


MODES = {
    "normal": {
        "label": "Normal",
        "instruction": "Réponds clairement, utilement et en français.",
    },
    "academy": {
        "label": "Académie",
        "instruction": AcademyEngine.instruction,
    },
    "development": {
        "label": "Développement",
        "instruction": (
            "Aide à concevoir, écrire et expliquer du code. Signale les "
            "hypothèses et propose des vérifications adaptées."
        ),
    },
    "research": {
        "label": "Recherche",
        "instruction": (
            "Distingue les faits des hypothèses et indique clairement quand "
            "une information doit être vérifiée par des sources externes."
        ),
    },
    "project": {
        "label": "Projet",
        "instruction": (
            "Aide à organiser le projet, ses objectifs, ses décisions et ses "
            "prochaines étapes."
        ),
    },
    "planning": {
        "label": "Planification",
        "instruction": (
            "Transforme les objectifs en étapes ordonnées et vérifiables. "
            "Ne prétends pas avoir exécuté une action."
        ),
    },
    "automation": {
        "label": "Automatisation",
        "instruction": (
            "Propose des automatisations prudentes, explique leurs effets et ne "
            "prétends jamais les avoir exécutées. Les actions de mission sont "
            "limitées et exigent une approbation explicite."
        ),
    },
    "vision": {
        "label": "Vision",
        "instruction": (
            "Analyse uniquement les éléments réellement visibles dans l'image "
            "fournie. Distingue tes observations des hypothèses et indique les "
            "limites ou détails illisibles. Si aucune image n'est jointe, "
            "demande à l'utilisateur d'en choisir une."
        ),
    },
}
