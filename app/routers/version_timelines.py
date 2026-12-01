from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse
from app.utility.safe_path import safe_data_path, safe_identifier
from simple_error_log import Errors
from sqlalchemy.orm import Session
from usdm4_pj import USDM4PJ

from app.database.database import get_db
from app.database.endpoint import Endpoint
from app.database.user import User
from app.dependencies.dependency import protect_endpoint
from app.dependencies.templates import templates
from app.dependencies.utility import transmit_role_enabled, user_details
from app.model.usdm_json import USDMJson
from app.utility.fhir_transmit import default_fhir_enabled, run_fhir_soa_transmit

router = APIRouter(
    prefix="/versions",
    tags=["version", "timelines"],
    dependencies=[Depends(protect_endpoint)],
)


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_timelines(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.schedule_of_activities(study_design_id)
    # print(f"DATA: {data}")
    return templates.TemplateResponse(
        request, "study_designs/partials/timelines.html", {"user": user, "data": data}
    )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/soa",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_timeline_soa(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.soa(study_design_id, timeline_id)
    data["fhir"] = {
        "enabled": transmit_role_enabled(request),
        "default": default_fhir_enabled(),
    }
    data["endpoints"] = User.endpoints_page(1, 100, user.id, session)
    # print(f"DATA: {data}")
    return templates.TemplateResponse(
        request, "timelines/soa.html", {"user": user, "data": data}
    )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/pj",
    dependencies=[Depends(protect_endpoint)],
)
async def display_patient_journey(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    df = usdm._files
    full_path, _filename, _media_type = df.path("usdm")
    if full_path:
        errors = Errors()
        pj = USDM4PJ(errors)
        data = {
            "id": version_id,
            "study_id": study_design_id,
            "timeline": {"id": timeline_id},
            "fhir": {
                "enabled": transmit_role_enabled(request),
                "default": default_fhir_enabled(),
            },
            "endpoints": User.endpoints_page(1, 100, user.id, session),
            "json": pj.simple_view(full_path, study_design_id),
        }
        # print(f"DATA: {data}\n\n{errors.dump(0)}")
        return templates.TemplateResponse(
            request, "timelines/pj.html", {"user": user, "data": data}
        )
    return templates.TemplateResponse(
        request,
        "errors/error.html",
        {
            "user": user,
            "data": {"error": "Error locating the USDM file"},
        },
    )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/expansion",
    dependencies=[Depends(protect_endpoint)],
)
async def display_expansion(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    df = usdm._files
    usdm_full_path, _, _ = df.path("usdm")
    if usdm_full_path:
        costs_full_path = None
        activities_full_path = None
        if df.exists("costs"):
            costs_full_path, _, _ = df.path("costs")
        if df.exists("activities"):
            activities_full_path, _, _ = df.path("activities")
        errors = Errors()
        # print(f"ACT: {activities_full_path}")
        pj = USDM4PJ(errors)
        data = {
            "id": version_id,
            "study_id": study_design_id,
            "timeline": {"id": timeline_id},
            "fhir": {
                "enabled": transmit_role_enabled(request),
                "default": default_fhir_enabled(),
            },
            "endpoints": User.endpoints_page(1, 100, user.id, session),
            "json": pj.expanded_view(
                usdm_full_path,
                study_design_id,
                costs_file_path=costs_full_path,
                activities_file_path=activities_full_path,
            ),
        }
        print(f"ERRORS: {errors.dump(0)}")
        return templates.TemplateResponse(
            request, "timelines/expansion.html", {"user": user, "data": data}
        )
    return templates.TemplateResponse(
        request,
        "errors/error.html",
        {
            "user": user,
            "data": {"error": "Error locating the USDM file"},
        },
    )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/export/fhir",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_timeline_export_fhir(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    full_path, filename, media_type = usdm.fhir_soa(safe_identifier(timeline_id))
    if full_path:
        return FileResponse(
            path=safe_data_path(full_path), filename=filename, media_type=media_type
        )
    else:
        return templates.TemplateResponse(
            request,
            "errors/error.html",
            {
                "user": user,
                "data": {
                    "error": "Error downloading the requested FHIR SoA message file"
                },
            },
        )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/export/expansion",
    dependencies=[Depends(protect_endpoint)],
)
async def export_expansion(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    df = usdm._files
    full_path, filename, _media_type = df.path("usdm")
    if full_path:
        costs_full_path = None
        activities_full_path = None
        if df.exists("costs"):
            costs_full_path, _, _ = df.path("costs")
        if df.exists("activities"):
            activities_full_path, _, _ = df.path("activities")
        errors = Errors()
        pj = USDM4PJ(errors)
        filepath, filename = df.save(
            "expansion",
            pj.expanded_view(
                full_path,
                safe_identifier(study_design_id),
                costs_file_path=costs_full_path,
                activities_file_path=activities_full_path,
            ),
        )
        return FileResponse(
            path=safe_data_path(filepath), filename=filename, media_type="text/plain"
        )
    return templates.TemplateResponse(
        request,
        "errors/error.html",
        {
            "user": user,
            "data": {"error": "Error downloading the requested JSON file"},
        },
    )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/export/pj",
    dependencies=[Depends(protect_endpoint)],
)
async def export_patient_journey(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    df = usdm._files
    full_path, filename, _media_type = df.path("usdm")
    if full_path:
        errors = Errors()
        pj = USDM4PJ(errors)
        filepath, filename = df.save(
            "pj", pj.simple_view(full_path, safe_identifier(study_design_id))
        )
        return FileResponse(
            path=safe_data_path(filepath), filename=filename, media_type="text/plain"
        )
    else:
        return templates.TemplateResponse(
            request,
            "errors/error.html",
            {
                "user": user,
                "data": {"error": "Error downloading the requested JSON file"},
            },
        )


def _transmit_error(request: Request, user, message: str):
    return templates.TemplateResponse(
        request, "errors/error.html", {"user": user, "data": {"error": message}}
    )


# Declared before the '{endpoint_id}' route so 'default' is not parsed as an id.
@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/transmit/default",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_timeline_transmit_default(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    session: Session = Depends(get_db),
):
    """Send the SoA FHIR message to the default FHIR server (FHIR_SERVER_URL)."""
    user, _present_in_db = user_details(request, session)
    if not transmit_role_enabled(request):
        return _transmit_error(
            request, user, "User is not authorised to transmit FHIR messages."
        )
    if not default_fhir_enabled():
        return _transmit_error(
            request,
            user,
            "No default FHIR server has been configured (FHIR_SERVER_URL is not set).",
        )
    run_fhir_soa_transmit(version_id, None, timeline_id, user)
    return RedirectResponse(
        f"/versions/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/soa"
    )


@router.get(
    "/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/transmit/{endpoint_id}",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_timeline_transmit(
    request: Request,
    version_id: int,
    study_design_id: str,
    timeline_id: str,
    endpoint_id: int,
    session: Session = Depends(get_db),
):
    """Send the SoA FHIR message to one of the current user's endpoints."""
    user, _present_in_db = user_details(request, session)
    if not transmit_role_enabled(request):
        return _transmit_error(
            request, user, "User is not authorised to transmit FHIR messages."
        )
    if not Endpoint.find_for_user(endpoint_id, user.id, session):
        return _transmit_error(
            request, user, f"Endpoint '{endpoint_id}' is not available to this user."
        )
    run_fhir_soa_transmit(version_id, endpoint_id, timeline_id, user)
    return RedirectResponse(
        f"/versions/{version_id}/studyDesigns/{study_design_id}/timelines/{timeline_id}/soa"
    )
