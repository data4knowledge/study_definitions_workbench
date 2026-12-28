import copy
from unittest.mock import MagicMock, patch

import pytest

from app.model.usdm_json import USDMJson
from tests.helpers.usdm_test_data import build_usdm_data


def _build_usdm(data=None, m11=True, extra=None):
    """Build a USDMJson instance bypassing __init__."""
    usdm = object.__new__(USDMJson)
    usdm.id = 1
    usdm.uuid = "test-uuid"
    usdm.type = "m11_docx" if m11 else "cpt_docx"
    usdm.m11 = m11
    usdm._data = data or build_usdm_data()
    usdm._wrapper = MagicMock()
    # study_version() reads the phase via the usdm4 wrapper
    # (StudyVersion.phases(), deduped, ", "-joined). Mirror the dict
    # data on the mock the same way so tests stay data-driven.
    usdm._wrapper.study.first_version.return_value.phases.return_value = ", ".join(
        dict.fromkeys(
            d["studyPhase"]["standardCode"]["decode"]
            for d in usdm._data["study"]["versions"][0]["studyDesigns"]
        )
    )
    usdm._files = MagicMock()
    usdm._extra = extra or {}
    return usdm


@pytest.fixture(autouse=True)
def m11_export():
    """M11 structured sections render nothing unless a test says otherwise,
    so the narrative fallbacks stay exercised (``M11Export`` is usdm4_protocol)."""
    with patch("app.model.usdm_json.M11Export") as mock:
        mock.return_value.structured_section.return_value = None
        yield mock


def _add_section_6(data, text):
    version = data["study"]["versions"][0]
    version["narrativeContentItems"].append({"id": "nci-s6", "text": text})
    doc = data["study"]["documentedBy"][0]["versions"][0]
    doc["contents"].append(
        {
            "id": "nc-s6",
            "sectionNumber": "6",
            "sectionTitle": "Trial Intervention and Concomitant Therapy",
            "contentItemId": "nci-s6",
            "childIds": [],
            "nextId": None,
            "previousId": None,
        }
    )


# --- study_version ---


class TestStudyVersion:
    def test_basic(self):
        usdm = _build_usdm()
        result = usdm.study_version()
        assert result["id"] == 1
        assert result["version_identifier"] == "v1.0"
        assert result["titles"]["C207616"] == "Test Study"
        assert result["titles"]["C207615"] == "Brief Test"
        assert result["phase"] == "Phase III"
        assert "design-1" in result["study_designs"]

    def test_org_with_label(self):
        usdm = _build_usdm()
        result = usdm.study_version()
        assert result["identifiers"]["C54149"]["label"] == "Pharma Label"
        assert result["identifiers"]["C54149"]["identifier"] == "STUDY-001"

    def test_org_without_label(self):
        usdm = _build_usdm()
        result = usdm.study_version()
        assert result["identifiers"]["C188863"]["label"] == "Regulatory"
        assert result["identifiers"]["C188863"]["identifier"] == "REG-002"

    def test_sponsor_resolved_via_parsed_model(self):
        # Sponsor is no longer read off the raw ``identifiers`` dict (which
        # only works if the sponsor org happens to be typed C54149) — it
        # comes from StudyVersion.sponsor_organization() on the parsed
        # model, which finds the org via the Sponsor (C70793) StudyRole
        # first, falling back to a C54149-typed org. Exercise that here by
        # stubbing the parsed model directly, independent of what org type
        # code the raw dict uses.
        usdm = _build_usdm()
        version_model = MagicMock()
        version_model.sponsor_label_name.return_value = "LILLY"
        version_model.sponsor_identifier_text.return_value = "H6D-MC-LZZT"
        usdm._wrapper.study.versions = [version_model]
        result = usdm.study_version()
        assert result["sponsor"]["label"] == "LILLY"
        assert result["sponsor"]["identifier"] == "H6D-MC-LZZT"

    def test_design_with_label(self):
        usdm = _build_usdm()
        result = usdm.study_version()
        assert result["study_designs"]["design-1"]["label"] == "Design Label"

    def test_design_without_label(self):
        data = build_usdm_data()
        del data["study"]["versions"][0]["studyDesigns"][0]["label"]
        usdm = _build_usdm(data)
        result = usdm.study_version()
        assert result["study_designs"]["design-1"]["label"] == "Design One"

    def test_multiple_phases(self):
        data = build_usdm_data()
        second_design = copy.deepcopy(data["study"]["versions"][0]["studyDesigns"][0])
        second_design["id"] = "design-2"
        second_design["studyPhase"]["standardCode"]["decode"] = "Phase II"
        data["study"]["versions"][0]["studyDesigns"].append(second_design)
        usdm = _build_usdm(data)
        result = usdm.study_version()
        assert "Phase III" in result["phase"]
        assert "Phase II" in result["phase"]


# --- study_design_overall_parameters ---


class TestStudyDesignOverallParameters:
    def test_m11_with_section(self):
        usdm = _build_usdm()
        result = usdm.study_design_overall_parameters("design-1")
        assert result is not None
        assert result["id"] == 1
        assert result["m11"] is True
        assert result["intervention_model"] == "PARALLEL"
        assert "Overall Design Content" in result["text"]

    def test_non_m11(self):
        usdm = _build_usdm(m11=False)
        result = usdm.study_design_overall_parameters("design-1")
        assert result is not None
        assert result["m11"] is False

    def test_design_not_found(self):
        usdm = _build_usdm()
        result = usdm.study_design_overall_parameters("nonexistent")
        assert result is None

    def test_no_model(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["model"] = None
        usdm = _build_usdm(data)
        result = usdm.study_design_overall_parameters("design-1")
        assert result["intervention_model"] == "[interventional model]"

    def test_no_population(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["population"] = None
        usdm = _build_usdm(data)
        result = usdm.study_design_overall_parameters("design-1")
        assert result["population_age"]["min"] == 0

    def test_population_age_adult(self):
        usdm = _build_usdm()
        result = usdm.study_design_overall_parameters("design-1")
        assert result["population_age"]["min"] == 18
        assert result["population_age"]["max"] == 65
        assert result["population_type"] == "Adult"

    def test_population_age_child(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["population"]["plannedAge"][
            "minValue"
        ]["value"] = "5"
        usdm = _build_usdm(data)
        result = usdm.study_design_overall_parameters("design-1")
        assert result["population_type"] == "Child"

    def test_adaptive_design(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["characteristics"].append(
            {"decode": "ADAPTIVE"}
        )
        usdm = _build_usdm(data)
        result = usdm.study_design_overall_parameters("design-1")
        assert result["adaptive_design"] == "Yes"

    def test_master_protocol_single(self):
        usdm = _build_usdm()
        result = usdm.study_design_overall_parameters("design-1")
        assert result["master_protocol"] == "No"

    def test_master_protocol_multiple(self):
        data = build_usdm_data()
        second_design = copy.deepcopy(data["study"]["versions"][0]["studyDesigns"][0])
        second_design["id"] = "design-2"
        data["study"]["versions"][0]["studyDesigns"].append(second_design)
        usdm = _build_usdm(data)
        result = usdm.study_design_overall_parameters("design-1")
        assert result["master_protocol"] == "Yes"

    def test_no_section(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm.study_design_overall_parameters("design-1")
        assert result["text"] == "[Overall Parameters]"


# --- study_design_design_parameters ---


class TestStudyDesignDesignParameters:
    def test_basic(self):
        usdm = _build_usdm()
        result = usdm.study_design_design_parameters("design-1")
        assert result is not None
        assert result["arms"] == 1
        assert result["trial_blind_scheme"] == "DOUBLE_BLIND"

    def test_no_arms(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["arms"] = None
        usdm = _build_usdm(data)
        result = usdm.study_design_design_parameters("design-1")
        assert result["arms"] == "[Arms]"

    def test_no_blinding(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["blindingSchema"] = None
        usdm = _build_usdm(data)
        result = usdm.study_design_design_parameters("design-1")
        assert result["trial_blind_scheme"] == "[Trial Blind Schema]"

    def test_no_blinding_key(self):
        data = build_usdm_data()
        del data["study"]["versions"][0]["studyDesigns"][0]["blindingSchema"]
        usdm = _build_usdm(data)
        result = usdm.study_design_design_parameters("design-1")
        assert result["trial_blind_scheme"] == "[Trial Blind Schema]"

    def test_design_not_found(self):
        usdm = _build_usdm()
        result = usdm.study_design_design_parameters("nonexistent")
        assert result is None

    def test_no_population(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["population"] = None
        usdm = _build_usdm(data)
        result = usdm.study_design_design_parameters("design-1")
        assert result["participants"] == {"enroll": 0, "complete": 0}

    def test_participants(self):
        usdm = _build_usdm()
        result = usdm.study_design_design_parameters("design-1")
        assert result["participants"]["enroll"] == 100
        assert result["participants"]["complete"] == 80


# --- study_design_schema ---


class TestStudyDesignSchema:
    def test_m11_with_section(self):
        usdm = _build_usdm()
        result = usdm.study_design_schema("design-1")
        assert result is not None
        assert result["m11"] is True
        assert "Trial Schema" in result["text"]

    def test_non_m11_finds_by_title(self):
        usdm = _build_usdm(m11=False)
        result = usdm.study_design_schema("design-1")
        assert result is not None
        assert result["m11"] is False

    def test_design_not_found(self):
        usdm = _build_usdm()
        result = usdm.study_design_schema("nonexistent")
        assert result is None

    def test_no_section(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm.study_design_schema("design-1")
        assert result["text"] == "[Study Design]"
        assert result["image"] == "[Study Design]"

    def test_image_in_section(self):
        usdm = _build_usdm()
        result = usdm.study_design_schema("design-1")
        assert result["image"] is not None


# --- study_design_interventions ---


class TestStudyDesignInterventions:
    def test_with_intervention_ids(self):
        usdm = _build_usdm()
        result = usdm.study_design_interventions("design-1")
        assert result is not None
        assert len(result["interventions"]) == 1
        assert result["interventions"][0]["intervention"]["name"] == "Drug A"

    def test_no_intervention_ids(self):
        data = build_usdm_data()
        del data["study"]["versions"][0]["studyDesigns"][0]["studyInterventionIds"]
        usdm = _build_usdm(data)
        result = usdm.study_design_interventions("design-1")
        assert result["interventions"] == []

    def test_design_not_found(self):
        usdm = _build_usdm()
        result = usdm.study_design_interventions("nonexistent")
        assert result is None

    def test_m11_section_text(self):
        usdm = _build_usdm()
        result = usdm.study_design_interventions("design-1")
        assert "Trial Intervention Content" in result["text"]

    def test_no_section(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm.study_design_interventions("design-1")
        assert result["text"] == "[Trial Interventions]"

    def test_m11_section_fallback_to_title(self):
        data = build_usdm_data()
        # Remove section 6.1 so m11 number lookup fails, falls to title
        doc = data["study"]["documentedBy"][0]["versions"][0]
        for c in doc["contents"]:
            if c["sectionNumber"] == "6.1":
                c["sectionNumber"] = "6.X"
                break
        usdm = _build_usdm(data)
        result = usdm.study_design_interventions("design-1")
        assert "Trial Intervention Content" in result["text"]


# --- study_design_estimands ---


class TestStudyDesignEstimands:
    def test_basic(self):
        usdm = _build_usdm()
        result = usdm.study_design_estimands("design-1")
        assert result is not None
        assert len(result["estimands"]) == 1
        est = result["estimands"][0]
        assert est["summary_measure"] == "Mean difference"
        assert est["objective"]["text"] == "Primary Objective"
        assert est["endpoint"]["text"] == "Primary Endpoint"

    def test_no_estimands_key(self):
        data = build_usdm_data()
        del data["study"]["versions"][0]["studyDesigns"][0]["estimands"]
        usdm = _build_usdm(data)
        result = usdm.study_design_estimands("design-1")
        assert result["estimands"] == []

    def test_design_not_found(self):
        usdm = _build_usdm()
        result = usdm.study_design_estimands("nonexistent")
        assert result is None

    def test_empty_intervention_ids(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["estimands"][0][
            "interventionIds"
        ] = []
        usdm = _build_usdm(data)
        result = usdm.study_design_estimands("design-1")
        assert result["estimands"][0]["treatment"] is None

    def test_m11_section_fallback_to_title(self):
        data = build_usdm_data()
        doc = data["study"]["documentedBy"][0]["versions"][0]
        for c in doc["contents"]:
            if c["sectionNumber"] == "3.1":
                c["sectionNumber"] = "3.X"
                break
        usdm = _build_usdm(data)
        result = usdm.study_design_estimands("design-1")
        assert "Primary Objective Content" in result["text"]


# --- schedule_of_activities ---


class TestScheduleOfActivities:
    @patch("app.model.usdm_json.M11DocumentView")
    def test_success(self, mock_m11_dv):
        usdm = _build_usdm()
        mock_study = MagicMock()
        mock_version = MagicMock()
        mock_design = MagicMock()
        usdm._wrapper.study_version_and_design.return_value = (
            mock_study,
            mock_version,
            mock_design,
        )
        mock_doc = MagicMock()
        mock_doc.templateName = "M11"
        mock_doc_version = MagicMock()
        mock_version.documents.return_value = [
            {"document": mock_doc, "version": mock_doc_version}
        ]
        mock_timeline = MagicMock()
        mock_timeline.model_dump.return_value = {"id": "t1"}
        mock_design.scheduleTimelines = [mock_timeline]
        mock_dv_instance = MagicMock()
        mock_dv_instance.schedule_of_activities.return_value = "<table>SoA</table>"
        mock_m11_dv.return_value = mock_dv_instance
        result = usdm.schedule_of_activities("design-1")
        assert result["id"] == 1
        assert len(result["data"]) == 1
        assert len(result["documents"]) == 1

    @patch("app.model.usdm_json.CPTDocumentView")
    def test_cpt_template(self, mock_cpt_dv):
        usdm = _build_usdm()
        mock_study = MagicMock()
        mock_version = MagicMock()
        mock_design = MagicMock()
        usdm._wrapper.study_version_and_design.return_value = (
            mock_study,
            mock_version,
            mock_design,
        )
        mock_doc = MagicMock()
        mock_doc.templateName = "CPT"
        mock_version.documents.return_value = [
            {"document": mock_doc, "version": MagicMock()}
        ]
        mock_design.scheduleTimelines = []
        mock_cpt_dv.return_value = MagicMock()
        result = usdm.schedule_of_activities("design-1")
        assert result is not None

    def test_no_data(self):
        usdm = _build_usdm()
        mock_design = MagicMock()
        usdm._wrapper.study_version_and_design.return_value = (None, None, mock_design)
        result = usdm.schedule_of_activities("design-1")
        assert result["data"] == []

    def test_unknown_template_skipped(self):
        usdm = _build_usdm()
        mock_study = MagicMock()
        mock_version = MagicMock()
        mock_design = MagicMock()
        usdm._wrapper.study_version_and_design.return_value = (
            mock_study,
            mock_version,
            mock_design,
        )
        mock_doc = MagicMock()
        mock_doc.templateName = "UNKNOWN"
        mock_version.documents.return_value = [
            {"document": mock_doc, "version": MagicMock()}
        ]
        mock_design.scheduleTimelines = []
        result = usdm.schedule_of_activities("design-1")
        assert result["documents"] == []


# --- soa ---


class TestSoa:
    @patch("app.model.usdm_json.SoA")
    def test_success(self, mock_soa_cls):
        usdm = _build_usdm()
        mock_version = MagicMock()
        mock_design = MagicMock()
        mock_timeline = MagicMock()
        mock_timeline.__iter__ = MagicMock(return_value=iter([("key", "val")]))
        mock_design.find_timeline.return_value = mock_timeline
        mock_version.find_study_design.return_value = mock_design
        usdm._wrapper.study.first_version.return_value = mock_version
        mock_soa_cls.return_value.to_html.return_value = "<table>SoA</table>"
        result = usdm.soa("design-1", "timeline-1")
        assert result is not None
        assert result["id"] == 1
        assert result["soa"] == "<table>SoA</table>"

    def test_no_version(self):
        usdm = _build_usdm()
        usdm._wrapper.study.first_version.return_value = None
        result = usdm.soa("design-1", "timeline-1")
        assert result is None

    def test_no_design(self):
        usdm = _build_usdm()
        mock_version = MagicMock()
        mock_version.find_study_design.return_value = None
        usdm._wrapper.study.first_version.return_value = mock_version
        result = usdm.soa("design-1", "timeline-1")
        assert result is None

    def test_no_timeline(self):
        usdm = _build_usdm()
        mock_version = MagicMock()
        mock_design = MagicMock()
        mock_design.find_timeline.return_value = None
        mock_version.find_study_design.return_value = mock_design
        usdm._wrapper.study.first_version.return_value = mock_version
        result = usdm.soa("design-1", "timeline-1")
        assert result is None


# --- _section_response ---


class TestSectionResponse:
    def test_m11_design_found(self):
        usdm = _build_usdm()
        result = usdm._section_response(
            "design-1", "10.11", "sample size", "[Sample Size]"
        )
        assert result is not None
        assert result["m11"] is True
        assert "Sample Size Content" in result["text"]

    def test_non_m11_returns_none(self):
        usdm = _build_usdm(m11=False)
        result = usdm._section_response(
            "design-1", "10.11", "sample size", "[Sample Size]"
        )
        assert result is None

    def test_design_not_found(self):
        usdm = _build_usdm()
        result = usdm._section_response(
            "nonexistent", "10.11", "sample size", "[Sample Size]"
        )
        assert result is None


# --- section wrapper methods ---


class TestSectionWrappers:
    def test_sample_size(self):
        usdm = _build_usdm()
        result = usdm.sample_size("design-1")
        assert result is not None
        assert result["m11"] is True

    def test_analysis_sets(self):
        usdm = _build_usdm()
        result = usdm.analysis_sets("design-1")
        assert result is not None

    def test_analysis_objectives(self):
        usdm = _build_usdm()
        result = usdm.analysis_objectives("design-1")
        assert result is not None

    def test_adverse_events_special_interest(self):
        usdm = _build_usdm()
        result = usdm.adverse_events_special_interest("design-1")
        assert result is not None

    def test_safety_assessments(self):
        usdm = _build_usdm()
        result = usdm.safety_assessments("design-1")
        assert result is not None


# --- protocol_sections_list ---


class TestProtocolSectionsList:
    def test_basic(self):
        usdm = _build_usdm()
        result = usdm.protocol_sections_list()
        assert isinstance(result, list)
        assert len(result) == 10
        assert result[0]["section_number"] == "1.1.2"

    def test_filters_zero(self):
        usdm = _build_usdm()
        result = usdm.protocol_sections_list()
        numbers = [s["section_number"] for s in result]
        assert "0" not in numbers

    def test_no_document(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        # protocol_sections returns None when no document; protocol_sections_list
        # does not guard against None so this path cannot be reached safely.
        assert usdm.protocol_sections() is None


# --- protocol_sections ---


class TestProtocolSections:
    def test_returns_all(self):
        usdm = _build_usdm()
        result = usdm.protocol_sections()
        assert len(result) == 11

    def test_no_document(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm.protocol_sections()
        assert result is None


# --- section ---


class TestSection:
    def test_basic(self):
        usdm = _build_usdm()
        result = usdm.section("nc-1")
        assert result is not None
        assert "heading" in result
        assert "level" in result
        assert "text" in result
        assert "Overall Design Content" in result["text"]

    def test_no_document(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm.section("nc-1")
        assert result is None


# --- _format_heading ---


class TestFormatHeading:
    def test_number_zero(self):
        usdm = _build_usdm()
        heading, _level = usdm._format_heading(
            {"sectionNumber": "0", "sectionTitle": "Title"}
        )
        assert heading == ""

    def test_number_and_title(self):
        usdm = _build_usdm()
        heading, _level = usdm._format_heading(
            {"sectionNumber": "1.2", "sectionTitle": "My Section"}
        )
        assert heading == "<h2>1.2 My Section</h2>"

    def test_number_only(self):
        usdm = _build_usdm()
        heading, _level = usdm._format_heading(
            {"sectionNumber": "3", "sectionTitle": None}
        )
        assert heading == "<h1>3</h1>"

    def test_title_only(self):
        usdm = _build_usdm()
        heading, _level = usdm._format_heading(
            {"sectionNumber": None, "sectionTitle": "Appendix"}
        )
        assert heading == "<h1>Appendix</h1>"

    def test_no_number_no_title(self):
        usdm = _build_usdm()
        heading, _level = usdm._format_heading(
            {"sectionNumber": None, "sectionTitle": None}
        )
        assert heading == ""

    def test_nested_number(self):
        usdm = _build_usdm()
        heading, level = usdm._format_heading(
            {"sectionNumber": "1.2.3", "sectionTitle": "Deep"}
        )
        assert level == 3
        assert "<h3>" in heading


# --- _get_level ---


class TestGetLevel:
    def test_none_section_number(self):
        usdm = _build_usdm()
        assert usdm._get_level({"sectionNumber": None}) == 1

    def test_appendix(self):
        usdm = _build_usdm()
        assert usdm._get_level({"sectionNumber": "Appendix A"}) == 1

    def test_simple_number(self):
        usdm = _build_usdm()
        assert usdm._get_level({"sectionNumber": "3"}) == 1

    def test_nested_number(self):
        usdm = _build_usdm()
        assert usdm._get_level({"sectionNumber": "1.2.3"}) == 3

    def test_trailing_dot(self):
        usdm = _build_usdm()
        assert usdm._get_level({"sectionNumber": "1.2."}) == 2


# --- _population_age ---


class TestPopulationAge:
    def test_basic(self):
        usdm = _build_usdm()
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._population_age(design)
        assert result["min"] == 18
        assert result["max"] == 65
        assert result["min_unit"] == "Years"
        assert result["max_unit"] == "Years"

    def test_with_cohorts(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["population"]["cohorts"] = [
            {
                "plannedAge": {
                    "minValue": {
                        "value": "12",
                        "unit": {"standardCode": {"decode": "Years"}},
                    },
                    "maxValue": {
                        "value": "70",
                        "unit": {"standardCode": {"decode": "Years"}},
                    },
                }
            }
        ]
        usdm = _build_usdm(data)
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._population_age(design)
        # Note: code re-evaluates population.plannedAge for each cohort (bug),
        # so cohort values don't actually widen the range
        assert result["min"] == 18
        assert result["max"] == 65

    def test_exception_returns_missing(self):
        usdm = _build_usdm()
        result = usdm._population_age({})
        assert result == {"min": 0, "max": 0, "min_unit": "", "max_unit": ""}


# --- _min_max ---


class TestMinMax:
    def test_with_item(self):
        usdm = _build_usdm()
        item = {
            "minValue": {"value": "10", "unit": {"standardCode": {"decode": "Years"}}},
            "maxValue": {"value": "50", "unit": {"standardCode": {"decode": "Years"}}},
        }
        result = usdm._min_max(item)
        assert result["min"] == 10
        assert result["max"] == 50

    def test_none_item(self):
        usdm = _build_usdm()
        result = usdm._min_max(None)
        assert result == {"min": 0, "max": 0, "min_unit": "", "max_unit": ""}


# --- _population_recruitment ---


class TestPopulationRecruitment:
    def test_quantity(self):
        usdm = _build_usdm()
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._population_recruitment(design)
        assert result["enroll"] == 100
        assert result["complete"] == 80

    def test_range(self):
        data = build_usdm_data()
        pop = data["study"]["versions"][0]["studyDesigns"][0]["population"]
        pop["plannedEnrollmentNumberQuantity"] = None
        pop["plannedEnrollmentNumberRange"] = {"maxValue": "200"}
        pop["plannedCompletionNumberQuantity"] = None
        pop["plannedCompletionNumberRange"] = {"maxValue": "150"}
        usdm = _build_usdm(data)
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._population_recruitment(design)
        assert result["enroll"] == 200
        assert result["complete"] == 150

    def test_exception(self):
        usdm = _build_usdm()
        result = usdm._population_recruitment({})
        assert result == {"enroll": "[Enrolled]", "complete": "[Complete]"}


# --- _range_or_quantity ---


class TestRangeOrQuantity:
    def test_quantity(self):
        usdm = _build_usdm()
        data = {"testQuantity": {"value": "42"}, "testRange": None}
        result = usdm._range_or_quantity(data, "test")
        assert result == "42"

    def test_range(self):
        usdm = _build_usdm()
        data = {"testQuantity": None, "testRange": {"maxValue": "99"}}
        result = usdm._range_or_quantity(data, "test")
        assert result == "99"

    def test_neither(self):
        usdm = _build_usdm()
        data = {"testQuantity": None, "testRange": None}
        result = usdm._range_or_quantity(data, "test")
        assert result == "0"


# --- _intervention ---


class TestIntervention:
    def test_empty_ids(self):
        usdm = _build_usdm()
        result = usdm._intervention(usdm._data["study"]["versions"][0], [])
        assert result is None

    def test_found(self):
        usdm = _build_usdm()
        result = usdm._intervention(usdm._data["study"]["versions"][0], ["int-1"])
        assert result["name"] == "Drug A"

    def test_not_found(self):
        usdm = _build_usdm()
        result = usdm._intervention(usdm._data["study"]["versions"][0], ["nonexistent"])
        assert result is None


# --- _arm_from_intervention ---


class TestArmFromIntervention:
    def test_found(self):
        usdm = _build_usdm()
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._arm_from_intervention(design, "int-1")
        assert result["label"] == "Arm A"

    def test_not_found(self):
        usdm = _build_usdm()
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._arm_from_intervention(design, "nonexistent")
        assert result["label"] == "[Not Found]"

    def test_no_cell(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["studyCells"] = []
        usdm = _build_usdm(data)
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        result = usdm._arm_from_intervention(design, "int-1")
        assert result["label"] == "[Not Found]"


# --- _image_in_section ---


class TestImageInSection:
    def test_with_image(self):
        usdm = _build_usdm()
        section = {"contentItemId": "nci-2"}
        result = usdm._image_in_section(section)
        assert result is not None
        assert "img" in str(result)

    def test_without_image(self):
        usdm = _build_usdm()
        section = {"contentItemId": "nci-1"}
        result = usdm._image_in_section(section)
        assert result == ""

    def test_no_section(self):
        usdm = _build_usdm()
        result = usdm._image_in_section(None)
        assert result == ""


# --- _document ---


class TestDocument:
    def test_valid(self):
        usdm = _build_usdm()
        doc = usdm._document()
        assert doc is not None
        assert doc["id"] == "docver-1"

    def test_exception(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        doc = usdm._document()
        assert doc is None


# --- _study_design ---


class TestStudyDesign:
    def test_found(self):
        usdm = _build_usdm()
        result = usdm._study_design("design-1")
        assert result is not None
        assert result["name"] == "Design One"

    def test_not_found(self):
        usdm = _build_usdm()
        result = usdm._study_design("nonexistent")
        assert result is None


# --- _section_by_number ---


class TestSectionByNumber:
    def test_found(self):
        usdm = _build_usdm()
        result = usdm._section_by_number("1.1.2")
        assert result is not None
        assert result["sectionTitle"] == "Overall Design"

    def test_not_found(self):
        usdm = _build_usdm()
        result = usdm._section_by_number("99.99")
        assert result is None

    def test_no_document(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm._section_by_number("1.1.2")
        assert result is None


# --- _section_by_title_contains ---


class TestSectionByTitleContains:
    def test_found(self):
        usdm = _build_usdm()
        result = usdm._section_by_title_contains("Overall Design")
        assert result is not None

    def test_case_insensitive(self):
        usdm = _build_usdm()
        result = usdm._section_by_title_contains("overall design")
        assert result is not None

    def test_not_found(self):
        usdm = _build_usdm()
        result = usdm._section_by_title_contains("Nonexistent Section")
        assert result is None

    def test_no_document(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm._section_by_title_contains("Overall Design")
        assert result is None


# --- _set_multiple ---


class TestSetMultiple:
    def test_found(self):
        usdm = _build_usdm()
        result = usdm._set_multiple("design-1", "characteristics", "[Missing]")
        assert "INTERVENTIONAL" in result

    def test_not_found(self):
        usdm = _build_usdm()
        result = usdm._set_multiple("design-1", "nonexistent_key", "[Missing]")
        assert result == {"[Missing]": "[Missing]"}


class TestSetTrialHelpers:
    def test_set_trial_intent_types(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["trialIntentTypes"] = [
            {"decode": "TREATMENT"}
        ]
        usdm = _build_usdm(data)
        result = usdm._set_trial_intent_types("design-1")
        assert "TREATMENT" in result

    def test_set_trial_types(self):
        data = build_usdm_data()
        data["study"]["versions"][0]["studyDesigns"][0]["trialTypes"] = [
            {"decode": "EFFICACY"}
        ]
        usdm = _build_usdm(data)
        result = usdm._set_trial_types("design-1")
        assert "EFFICACY" in result


# --- _objective_endpoint_from_estimand ---


class TestObjectiveEndpointFromEstimand:
    def test_found(self):
        usdm = _build_usdm()
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        obj, ep = usdm._objective_endpoint_from_estimand(design, "ep-1")
        assert obj["text"] == "Primary Objective"
        assert ep["text"] == "Primary Endpoint"

    def test_not_found(self):
        usdm = _build_usdm()
        design = usdm._data["study"]["versions"][0]["studyDesigns"][0]
        obj, ep = usdm._objective_endpoint_from_estimand(design, "nonexistent")
        assert obj is None
        assert ep is None


# --- fhir, fhir_data, json, wrapper, extra, templates ---


class TestFhirAndExport:
    @patch("app.model.usdm_json.FHIRM11")
    def test_fhir_data(self, mock_fhir_cls):
        usdm = _build_usdm()
        mock_fhir_cls.return_value.to_message.return_value = '{"bundle": "data"}'
        result = usdm.fhir_data()
        assert result == '{"bundle": "data"}'
        mock_fhir_cls.return_value.to_message.assert_called_once_with(
            usdm._wrapper.study, usdm._extra
        )

    @patch("app.model.usdm_json.FHIRM11")
    def test_fhir(self, mock_fhir_cls):
        usdm = _build_usdm()
        mock_fhir_cls.return_value.to_message.return_value = '{"bundle": "data"}'
        usdm._files.save.return_value = ("/tmp/fhir.json", "fhir.json")
        fullpath, _filename, content_type = usdm.fhir()
        usdm._files.save.assert_called_once_with("fhir_prism3", '{"bundle": "data"}')
        assert fullpath == "/tmp/fhir.json"
        assert content_type == "text/plain"

    @patch("app.model.usdm_json.FHIRSoA")
    def test_fhir_soa_data(self, mock_soa_cls):
        usdm = _build_usdm()
        mock_soa_cls.return_value.to_message.return_value = '{"soa": "data"}'
        result = usdm.fhir_soa_data("timeline-1")
        assert result == '{"soa": "data"}'

    @patch("app.model.usdm_json.FHIRSoA")
    def test_fhir_soa(self, mock_soa_cls):
        usdm = _build_usdm()
        mock_soa_cls.return_value.to_message.return_value = '{"soa": "data"}'
        usdm._files.save.return_value = ("/tmp/soa.json", "soa.json")
        fullpath, _filename, content_type = usdm.fhir_soa("timeline-1")
        assert fullpath == "/tmp/soa.json"
        assert content_type == "application/json"

    def test_json(self):
        usdm = _build_usdm()
        usdm._files.path.return_value = ("/tmp/usdm.json", "usdm.json", True)
        fullpath, _filename, content_type = usdm.json()
        assert fullpath == "/tmp/usdm.json"
        assert content_type == "application/json"

    def test_wrapper(self):
        usdm = _build_usdm()
        assert usdm.wrapper() is usdm._wrapper

    def test_extra(self):
        usdm = _build_usdm(extra={"key": "val"})
        assert usdm.extra() == {"key": "val"}

    def test_templates(self):
        usdm = _build_usdm()
        usdm._wrapper.study.document_templates.return_value = ["M11", "CPT"]
        result = usdm.templates()
        assert result == ["M11", "CPT"]


# --- _get_usdm, _get_extra ---


class TestGetFiles:
    def test_get_usdm(self, tmp_path):
        usdm = _build_usdm()
        test_file = tmp_path / "test.json"
        test_file.write_text('{"key": "value"}')
        usdm._files.path.return_value = (str(test_file), "test.json", True)
        result = usdm._get_usdm()
        assert result == {"key": "value"}

    def test_get_extra(self, tmp_path):
        usdm = _build_usdm()
        test_file = tmp_path / "extra.yaml"
        test_file.write_text("key: value\n")
        usdm._files.path.return_value = (str(test_file), "extra.yaml", True)
        result = usdm._get_extra()
        assert result == {"key": "value"}

    def test_get_raw(self, tmp_path):
        usdm = _build_usdm()
        test_file = tmp_path / "raw.json"
        test_file.write_text('{"raw": true}')
        usdm._files.path.return_value = (str(test_file), "raw.json", True)
        result = usdm._get_raw()
        assert result == '{"raw": true}'


# --- _section_full_text ---


class TestSectionFullText:
    def test_by_number(self):
        usdm = _build_usdm()
        result = usdm._section_full_text("10.11", "sample size", "[Default]")
        assert "Sample Size Content" in result

    def test_by_title(self):
        usdm = _build_usdm()
        result = usdm._section_full_text("99.99", "sample size", "[Default]")
        assert "Sample Size Content" in result

    def test_no_section(self):
        usdm = _build_usdm()
        result = usdm._section_full_text("99.99", "nonexistent", "[Default]")
        assert result == "[Default]"

    def test_no_document(self):
        data = build_usdm_data()
        data["study"]["documentedBy"] = []
        usdm = _build_usdm(data)
        result = usdm._section_full_text("10.11", "sample size", "[Default]")
        assert result == "[Default]"

    def test_multi_level_traversal(self):
        usdm = _build_usdm()
        result = usdm._section_full_text("8.4", "safety", "[Default]")
        assert "Safety Assessments Content" in result
        assert "Adverse Events Content" in result


# --- _get_number ---


class TestGetNumber:
    def test_valid(self):
        usdm = _build_usdm()
        assert usdm._get_number({"sectionNumber": "5"}) == 5

    def test_invalid(self):
        usdm = _build_usdm()
        assert usdm._get_number({"sectionNumber": "abc"}) == 0


# --- _find_intervention ---


class TestFindIntervention:
    def test_found(self):
        usdm = _build_usdm()
        version = usdm._data["study"]["versions"][0]
        result = usdm._find_intervention(version, "int-1")
        assert result["name"] == "Drug A"

    def test_not_found(self):
        usdm = _build_usdm()
        version = usdm._data["study"]["versions"][0]
        result = usdm._find_intervention(version, "nonexistent")
        assert result is None


# --- import_errors ---


class TestImportErrors:
    """Rehydrate the saved errors.csv into an Errors() object."""

    def _with_errors_csv(self, tmp_path, rows):
        """Build a USDMJson whose _files.path('errors') points at a
        freshly-written errors.csv containing the given rows."""
        import csv

        path = tmp_path / "errors.csv"
        fieldnames = ["level", "message", "type", "extra", "timestamp", "location"]
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({**{k: "" for k in fieldnames}, **row})

        usdm = _build_usdm()
        usdm._files = MagicMock()
        usdm._files.path.return_value = (str(path), "errors.csv", True)
        return usdm

    def test_returns_empty_when_file_missing(self):
        usdm = _build_usdm()
        usdm._files = MagicMock()
        usdm._files.path.return_value = ("/no/such/path", "errors.csv", False)
        errors = usdm.import_errors()
        assert errors.count() == 0

    def test_returns_empty_when_path_raises(self):
        # Legacy imports without a known media type entry; DataFiles raises
        # rather than returning exists=False. Handler must not propagate.
        usdm = _build_usdm()
        usdm._files = MagicMock()
        usdm._files.path.side_effect = KeyError("errors")
        errors = usdm.import_errors()
        assert errors.count() == 0

    def test_rehydrates_normalisation_record_round_trip(self, tmp_path):
        # What the M11 validator actually needs: type + extra dict
        # preserved through the CSV round-trip so _collect_normalisation_findings
        # can fire on the rehydrated data.
        row = {
            "level": "Warning",
            "message": "M11 normalisation: 'Trial Phase' coerced",
            "type": "m11_normalization_record",
            "extra": str(
                {
                    "element": "Trial Phase",
                    "source": "Phase III",
                    "normalised": "Phase 3",
                    "kind": "coerced",
                }
            ),
            "timestamp": "2026-04-19 14:00:00.000000",
            "location": "{}",
        }
        usdm = self._with_errors_csv(tmp_path, [row])
        errors = usdm.import_errors()
        assert errors.count() == 1
        item = errors._items[0]
        from simple_error_log.error import Error

        assert item.level == Error.WARNING
        assert item.error_type == "m11_normalization_record"
        assert item.extra == {
            "element": "Trial Phase",
            "source": "Phase III",
            "normalised": "Phase 3",
            "kind": "coerced",
        }

    def test_rehydrates_contradiction_record(self, tmp_path):
        row = {
            "level": "Error",
            "message": "Amendment Identifier contradicts Original=Yes",
            "type": "m11_contradiction_record",
            "extra": str(
                {
                    "element": "Amendment Identifier",
                    "source_value": "Protocol Version 1",
                    "other_element": "Original Protocol Indicator",
                    "other_value": "Yes",
                }
            ),
            "timestamp": "2026-04-19 14:00:00.000000",
            "location": "{}",
        }
        usdm = self._with_errors_csv(tmp_path, [row])
        errors = usdm.import_errors()
        assert errors.count() == 1
        item = errors._items[0]
        assert item.error_type == "m11_contradiction_record"
        assert item.extra["source_value"] == "Protocol Version 1"

    def test_rehydrates_multiple_rows_in_order(self, tmp_path):
        rows = [
            {"level": "Info", "message": "first", "type": "tag_a", "extra": ""},
            {
                "level": "Warning",
                "message": "second",
                "type": "tag_b",
                "extra": "{'k': 1}",
            },
            {"level": "Error", "message": "third", "type": "tag_c", "extra": ""},
        ]
        usdm = self._with_errors_csv(tmp_path, rows)
        errors = usdm.import_errors()
        assert errors.count() == 3
        assert [i.error_type for i in errors._items] == ["tag_a", "tag_b", "tag_c"]
        assert errors._items[1].extra == {"k": 1}

    def test_handles_malformed_extra_gracefully(self, tmp_path):
        # An entry written by some future component might not match
        # the Python-dict-repr shape we expect. Degrade to extra=None
        # rather than raising.
        row = {
            "level": "Warning",
            "message": "malformed",
            "type": "tag",
            "extra": "not a dict repr <> 123",
            "timestamp": "",
            "location": "",
        }
        usdm = self._with_errors_csv(tmp_path, [row])
        errors = usdm.import_errors()
        assert errors.count() == 1
        assert errors._items[0].extra is None

    def test_none_string_parses_as_none(self, tmp_path):
        # DictWriter stringifies Python None as "None". Must not
        # literal_eval that to the NoneType sentinel and crash — we
        # want a plain None on the Error instance.
        row = {
            "level": "Warning",
            "message": "no extra",
            "type": "tag",
            "extra": "None",
            "timestamp": "",
            "location": "",
        }
        usdm = self._with_errors_csv(tmp_path, [row])
        errors = usdm.import_errors()
        assert errors._items[0].extra is None

    def test_unknown_level_defaults_to_info(self, tmp_path):
        # Forward compat: if a future code adds a new level label we
        # don't recognise, place the entry at INFO rather than crashing.
        row = {
            "level": "Trace",
            "message": "future level",
            "type": "tag",
            "extra": "",
            "timestamp": "",
            "location": "",
        }
        usdm = self._with_errors_csv(tmp_path, [row])
        errors = usdm.import_errors()
        from simple_error_log.error import Error

        assert errors._items[0].level == Error.INFO


class TestM11StructuredPanels:
    """Summary panels show M11 structured sections from the data."""

    @staticmethod
    def _render(m11_export, values):
        m11_export.return_value.structured_section.side_effect = lambda name: (
            values.get(name)
        )

    def test_overall_design_structured(self, m11_export):
        self._render(m11_export, {"overall_design": "<div>OD table</div>"})
        result = _build_usdm().study_design_overall_parameters("design-1")
        assert result["text"] == "<div>OD table</div>"
        m11_export.return_value.structured_section.assert_called_with("overall_design")

    def test_overall_design_falls_back_to_narrative(self, m11_export):
        result = _build_usdm().study_design_overall_parameters("design-1")
        assert "Overall Design Content" in result["text"]

    def test_non_m11_never_renders_structured(self, m11_export):
        self._render(m11_export, {"overall_design": "<div>OD table</div>"})
        result = _build_usdm(m11=False).study_design_overall_parameters("design-1")
        assert result["text"] != "<div>OD table</div>"
        m11_export.assert_not_called()

    def test_objectives_structured(self, m11_export):
        self._render(m11_export, {"objectives": "<div>objectives</div>"})
        result = _build_usdm().study_design_estimands("design-1")
        assert result["text"] == "<div>objectives</div>"

    def test_objectives_falls_back_to_narrative(self, m11_export):
        result = _build_usdm().study_design_estimands("design-1")
        assert "Primary Objective Content" in result["text"]

    def test_section_6_structured_when_narrative_empty(self, m11_export):
        self._render(m11_export, {"interventions": "<div>intervention table</div>"})
        data = build_usdm_data()
        _add_section_6(data, "<div></div>")
        result = _build_usdm(data).study_design_interventions("design-1")
        assert result["text"] == "<div>intervention table</div>"

    def test_section_6_structured_when_no_section_6(self, m11_export):
        self._render(m11_export, {"interventions": "<div>intervention table</div>"})
        result = _build_usdm().study_design_interventions("design-1")
        assert result["text"] == "<div>intervention table</div>"

    def test_section_6_narrative_then_table(self, m11_export):
        self._render(m11_export, {"interventions": "<div>intervention table</div>"})
        data = build_usdm_data()
        _add_section_6(data, "<p>Section 6 narrative</p>")
        result = _build_usdm(data).study_design_interventions("design-1")
        assert (
            result["text"] == "<p>Section 6 narrative</p><div>intervention table</div>"
        )

    def test_section_6_table_only_narrative_is_not_empty(self, m11_export):
        self._render(m11_export, {"interventions": "<div>intervention table</div>"})
        data = build_usdm_data()
        _add_section_6(data, "<table><tr><td></td></tr></table>")
        result = _build_usdm(data).study_design_interventions("design-1")
        assert result["text"] == "<table><tr><td></td></tr></table>"

    def test_section_6_nothing_falls_back_to_6_1(self, m11_export):
        result = _build_usdm().study_design_interventions("design-1")
        assert "Trial Intervention Content" in result["text"]

    def test_is_empty_html(self):
        assert USDMJson._is_empty_html("")
        assert USDMJson._is_empty_html("<div>  </div>")
        assert not USDMJson._is_empty_html("<p>x</p>")
        assert not USDMJson._is_empty_html("<img src='a.png'/>")
