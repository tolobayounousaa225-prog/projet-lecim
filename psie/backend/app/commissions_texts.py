"""Textes (FR/AR) du bloc « commissions techniques » (CNECI, CNVSP), de la liste publique des
manuels homologués et des statistiques publiques agrégées. Les traductions arabes sont à faire
relire par un locuteur avant mise en ligne."""


def _t(fr: str, ar: str) -> dict[str, str]:
    return {"fr": fr, "ar": ar}


COMMISSIONS_TEXTS = {
    "nav_group_commissions": _t("Commissions", "اللجان"),
    "nav_commissions": _t("CNECI / CNVSP", "اللجنتان"),
    "commissions_title": _t("Commissions techniques", "اللجان التقنية"),
    "commissions_intro": _t(
        "Calendrier des examens et concours de la Commission Nationale des Examens et Concours Islamiques "
        "(CNECI) et liste des manuels homologués par la Commission Nationale de Validation des Supports "
        "Pédagogiques (CNVSP). La liste des manuels actifs est publique.",
        "تقويم امتحانات ومباريات اللجنة الوطنية للامتحانات والمباريات الإسلامية (CNECI) وقائمة الكتب "
        "المدرسية المصادق عليها من اللجنة الوطنية لمصادقة الوسائل التعليمية (CNVSP). قائمة الكتب النشطة عمومية.",
    ),
    "tab_cneci": _t("CNECI — Examens et concours", "اللجنة الوطنية للامتحانات"),
    "tab_cnvsp": _t("CNVSP — Manuels homologués", "اللجنة الوطنية للكتب"),
    "cneci_add": _t("Ajouter un examen ou concours", "إضافة امتحان أو مباراة"),
    "cneci_intitule": _t("Intitulé", "العنوان"),
    "cneci_type": _t("Type", "النوع"),
    "cneci_niveau": _t("Niveau", "المستوى"),
    "cneci_date_debut": _t("Date de début", "تاريخ البدء"),
    "cneci_date_fin": _t("Date de fin", "تاريخ الانتهاء"),
    "cneci_lieu": _t("Lieu", "المكان"),
    "cneci_notes": _t("Notes", "ملاحظات"),
    "cneci_statut": _t("Statut", "الحالة"),
    "cneci_none": _t("Aucun examen ou concours enregistré.", "لا يوجد امتحان أو مباراة مسجلة."),
    "cneci_mark_closed": _t("Marquer clos", "وضع علامة مغلق"),
    "cneci_mark_planned": _t("Remettre prévu", "إعادة إلى مقرر"),
    "cnvsp_add": _t("Ajouter un manuel homologué", "إضافة كتاب مصادق عليه"),
    "cnvsp_titre": _t("Titre", "العنوان"),
    "cnvsp_matiere": _t("Matière", "المادة"),
    "cnvsp_niveau": _t("Niveau", "المستوى"),
    "cnvsp_editeur": _t("Éditeur", "الناشر"),
    "cnvsp_date_homologation": _t("Date d'homologation", "تاريخ المصادقة"),
    "cnvsp_reference": _t("Référence de la décision", "مرجع القرار"),
    "cnvsp_actif": _t("Actif (visible publiquement)", "نشط (مرئي للعموم)"),
    "cnvsp_none": _t("Aucun manuel homologué enregistré.", "لا يوجد كتاب مصادق عليه مسجل."),
    "cnvsp_deactivate": _t("Retirer de la liste publique", "إزالة من القائمة العمومية"),
    "cnvsp_reactivate": _t("Remettre dans la liste publique", "إعادة إلى القائمة العمومية"),
    "nav_public_manuals": _t("Manuels homologués", "الكتب المصادق عليها"),
    "manuals_public_title": _t("Manuels scolaires homologués", "الكتب المدرسية المصادق عليها"),
    "manuals_public_intro": _t(
        "Manuels homologués par la Commission Nationale de Validation des Supports Pédagogiques (CNVSP), "
        "à jour. Cette liste ne remplace pas les listes officielles des autorités de tutelle.",
        "الكتب المدرسية المصادق عليها من اللجنة الوطنية لمصادقة الوسائل التعليمية (CNVSP)، محدثة. "
        "هذه القائمة لا تحل محل القوائم الرسمية للجهات الوصية.",
    ),
    "manuals_public_none": _t("Aucun manuel homologué publié pour le moment.", "لا يوجد كتاب مصادق عليه منشور حاليا."),
    "nav_public_stats": _t("Statistiques", "الإحصائيات"),
    "stats_public_title": _t("Statistiques agrégées", "إحصائيات مجمّعة"),
    "stats_public_intro": _t(
        "Chiffres agrégés de toutes les faîtières membres, sans détail par organisation. "
        "Ne remplace pas les statistiques officielles.",
        "أرقام مجمّعة لجميع المنظمات الأعضاء، دون تفصيل حسب كل منظمة. لا تحل محل الإحصائيات الرسمية.",
    ),
    "stats_public_faitieres": _t("Faîtières couvertes", "المنظمات المغطاة"),
    "stats_public_success": _t("Taux de réussite aux examens", "نسبة النجاح في الامتحانات"),
    "stats_public_recovery": _t("Taux de recouvrement des cotisations", "نسبة تحصيل الاشتراكات"),
    "stats_public_year": _t("Année", "السنة"),
    "coverage_map_title": _t("Couverture scolaire nationale", "التغطية المدرسية الوطنية"),
    "coverage_map_intro": _t(
        "Écoles affiliées de toutes les faîtières, regroupées par DRENA (saisie libre par chaque faîtière, "
        "comme pour les délégués régionaux). Le schéma ne contient aucune coordonnée géographique : cet "
        "aperçu par DRENA tient lieu de carte.",
        "مدارس جميع المنظمات المنتسبة، مجمّعة حسب المديرية الجهوية (نص حر تدخله كل منظمة، كما هو الحال "
        "بالنسبة للمندوبين الجهويين). لا يحتوي النظام على أي إحداثيات جغرافية: هذا العرض حسب المديرية "
        "يقوم مقام الخريطة.",
    ),
    "coverage_map_chart": _t("Écoles par DRENA", "المدارس حسب المديرية"),
    "nav_coverage_map": _t("Couverture scolaire", "التغطية المدرسية"),
}
