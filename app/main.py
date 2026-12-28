import json
import os
import traceback

from d4k_ms_base.logger import application_logger
from fastapi import (
    Depends,
    FastAPI,
    Form,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from usdm4.data_store.data_store import DataStore

from app import SYSTEM_NAME, VERSION
from app.configuration.configuration import application_configuration
from app.database.database import get_db
from app.database.database_manager import DatabaseManager as DBM
from app.database.endpoint import Endpoint
from app.database.file_import import FileImport
from app.database.study import Study
from app.database.user import User
from app.database.user_endpoint import UserEndpoint
from app.database.version import Version
from app.dependencies.dependency import (
    protect_endpoint,
    set_middleware_secret,
)
from app.dependencies.templates import templates
from app.dependencies.utility import (
    admin_role_enabled,
    transmit_role_enabled,
    user_details,
)
from app.model.connection_manager import connection_manager
from app.model.email_auth import (
    generate_code,
    send_code_email,
    send_registration_notification,
    verify_code,
)
from app.model.exceptions import FindException, USDMLoadException
from app.model.file_handling.data_files import DataFiles
from app.model.file_handling.local_files import LocalFiles
from app.model.file_handling.pfda_files import PFDAFiles
from app.model.unified_diff.unified_diff import UnifiedDiff
from app.model.usdm_json import USDMJson
from app.routers import (
    help,
    imports,
    index,
    studies,
    transmissions,
    users,
    validate,
    version_timelines,
    versions,
)
from app.utility.fhir_transmit import default_fhir_enabled, run_fhir_m11_transmit

DataFiles.clean_and_tidy()
DataFiles.check()
LocalFiles.check()
database_manager = DBM()
database_manager.check()
database_manager.migrate()

app = FastAPI(
    title=SYSTEM_NAME,
    description="d4k Study Definitions Workbench. The Swiss Army Knife for DDF / USDM Study Definitions",
    version=VERSION,
)

application_logger.set_level(application_logger.DEBUG)
application_logger.info(f"Starting {SYSTEM_NAME}")

set_middleware_secret(app)
app.include_router(users.router)
app.include_router(transmissions.router)
app.include_router(versions.router)
app.include_router(version_timelines.router)
app.include_router(studies.router)
app.include_router(help.router)
app.include_router(index.router)
app.include_router(imports.router)
app.include_router(validate.router)


def _log_unhandled(
    request: Request, e: Exception, kind: str
) -> None:  # pragma: no cover
    """Log an unhandled exception with its traceback and the request that
    triggered it.

    The error page only shows ``str(e)``, which on its own says nothing
    about where the failure happened — a bare "'NoneType' object is not
    subscriptable" could come from any of a dozen call sites. The
    traceback goes to the application log so the one-liner on screen can
    be tied back to a line of code.
    """
    # Formatted from the exception object rather than format_exc() so it
    # is correct wherever the handler is called from.
    trace = "".join(traceback.format_exception(type(e), e, e.__traceback__))
    application_logger.error(
        f"{kind} handling {request.method} {request.url}: {e}\n{trace}"
    )


@app.exception_handler(Exception)
async def exception_callback_general(
    request: Request, e: Exception
):  # pragma: no cover
    _log_unhandled(request, e, "Unhandled exception")
    return templates.TemplateResponse(
        request,
        "errors/error.html",
        {"user": None, "data": {"error": f"An exception '{e}' was raised."}},
    )


@app.exception_handler(FindException)
async def exception_callback_find(
    request: Request, e: FindException
):  # pragma: no cover
    _log_unhandled(request, e, "Find exception")
    return templates.TemplateResponse(
        request,
        "errors/error.html",
        {"user": None, "data": {"error": f"A find exception '{e}' was raised."}},
    )


@app.exception_handler(USDMLoadException)
async def exception_callback_usdm_load(
    request: Request, e: USDMLoadException
):  # pragma: no cover
    _log_unhandled(request, e, "USDM load exception")
    return templates.TemplateResponse(
        request,
        "errors/error.html",
        {
            "user": None,
            "data": {
                "error": f"The stored file for this version failed USDM v4 validation: {e}"
            },
        },
    )


dir_path = os.path.dirname(os.path.realpath(__file__))
static_path = os.path.join(dir_path, "static")
app.mount("/static", StaticFiles(directory=static_path), name="static")
application_logger.info(f"Static dir set to '{static_path}'")


@app.websocket("/alerts/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):  # pragma: no cover
    await connection_manager.connect(user_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        connection_manager.disconnect(user_id, websocket)


@app.get("/")
def home(request: Request):
    response = templates.TemplateResponse(
        request, "home/home.html", {"data": {"version": VERSION}}
    )
    return response


@app.get("/login")
async def login(request: Request):
    if application_configuration.single_user:
        return RedirectResponse("/index")
    if "userinfo" in request.session:
        return RedirectResponse("/index")
    return templates.TemplateResponse(
        request, "auth/login.html", {"user": None, "data": {"error": None}}
    )


@app.post("/login")
async def login_submit(
    request: Request,
    email: str = Form(...),
    session: Session = Depends(get_db),
):
    email = email.strip().lower()
    user = User.find_by_email(email, session) if email else None
    if not user:
        return templates.TemplateResponse(
            request,
            "auth/login.html",
            {"user": None, "data": {"error": "Email not recognised"}},
        )
    code = generate_code(email)
    if not send_code_email(email, code):
        return templates.TemplateResponse(
            request,
            "auth/login.html",
            {"user": None, "data": {"error": "Failed to send code. Please try again."}},
        )
    return templates.TemplateResponse(
        request,
        "auth/verify.html",
        {"user": None, "data": {"email": email, "error": None}},
    )


@app.post("/verify")
async def verify(
    request: Request,
    email: str = Form(...),
    code: str = Form(...),
    session: Session = Depends(get_db),
):
    email = email.strip().lower()
    if not verify_code(email, code):
        return templates.TemplateResponse(
            request,
            "auth/verify.html",
            {
                "user": None,
                "data": {"email": email, "error": "Invalid or expired code"},
            },
        )
    user = User.find_by_email(email, session)
    if not user:
        return templates.TemplateResponse(
            request,
            "auth/login.html",
            {"user": None, "data": {"error": "Email not recognised"}},
        )
    request.session["userinfo"] = user.session_info()
    application_logger.info(f"User '{email}' authenticated via email code")
    return RedirectResponse("/index", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/register")
async def register_page(request: Request):
    if application_configuration.single_user:
        return RedirectResponse("/index")
    return templates.TemplateResponse(
        request, "auth/register.html", {"user": None, "data": {"error": None}}
    )


@app.post("/register")
async def register_submit(
    request: Request,
    email: str = Form(...),
    name: str = Form(...),
    session: Session = Depends(get_db),
):
    email = email.strip().lower()
    name = name.strip()
    if not email or not name:
        return templates.TemplateResponse(
            request,
            "auth/register.html",
            {"user": None, "data": {"error": "Email and name are required"}},
        )
    user, validation, existed = User.register(email, name, session)
    if user is None:
        message = (
            validation.get("display_name", {}).get("message")
            or "Could not register with those details"
        )
        return templates.TemplateResponse(
            request,
            "auth/register.html",
            {"user": None, "data": {"error": message}},
        )
    # Notify the configured address about genuinely new registrations.
    if not existed:
        send_registration_notification(email, name)
    # Registered (or already existed) — send a login code and verify.
    code = generate_code(email)
    if not send_code_email(email, code):
        return templates.TemplateResponse(
            request,
            "auth/register.html",
            {"user": None, "data": {"error": "Failed to send code. Please try again."}},
        )
    return templates.TemplateResponse(
        request,
        "auth/verify.html",
        {"user": None, "data": {"email": email, "error": None}},
    )


@app.get("/fileList", dependencies=[Depends(protect_endpoint)])
def file_list(request: Request, dir: str, url: str, session: Session = Depends(get_db)):
    user, _present_in_db = user_details(request, session)
    picker = application_configuration.file_picker
    valid, data, message = (
        PFDAFiles().dir(dir) if picker["pfda"] else LocalFiles().dir(dir)
    )
    data["url"] = url
    data["source"] = picker["source"]
    if valid:
        return templates.TemplateResponse(
            request,
            "import/partials/other_file_list.html",
            {"user": user, "data": data},
        )
    else:
        application_logger.error(message)
        return templates.TemplateResponse(
            request, "errors/partials/error.html", {"data": {"error": message}}
        )


@app.get("/versions/{id}/usdm", dependencies=[Depends(protect_endpoint)])
async def get_version_usdm_view(
    request: Request, id: int, session: Session = Depends(get_db)
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(id, session)
    data = {"version": usdm.study_version(), "version_id": id, "json": usdm._get_raw()}
    return templates.TemplateResponse(
        request, "study_versions/usdm.html", {"user": user, "data": data}
    )


@app.get("/versions/{id}/usdmExplore", dependencies=[Depends(protect_endpoint)])
async def get_version_usdm_explore(
    request: Request, id: int, session: Session = Depends(get_db)
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(id, session)
    version = Version.find(id, session)
    file_import = FileImport.find(version.import_id, session)
    files = DataFiles(file_import.uuid)
    fullpath, _filename, _exists = files.path("usdm")
    datastore = DataStore(fullpath)
    datastore.decompose()
    instances: dict[str, dict[str, dict]] = {}
    for instance in datastore.all_instances():
        klass = instances.setdefault(instance["instanceType"], {})
        klass[instance["id"]] = instance
    raw_json = json.dumps(instances)
    data = {"version": usdm.study_version(), "version_id": id, "json": raw_json}
    return templates.TemplateResponse(
        request, "study_versions/usdm_explore.html", {"user": user, "data": data}
    )


@app.get("/versions/{id}/usdmDiff", dependencies=[Depends(protect_endpoint)])
async def get_version_usdm_diff(
    request: Request, id: int, previous: int, session: Session = Depends(get_db)
):
    user, _present_in_db = user_details(request, session)
    curr_usdm = USDMJson(id, session)
    prev_usdm = USDMJson(previous, session)
    curr_lines = curr_usdm._get_raw().split("\n")
    prev_lines = prev_usdm._get_raw().split("\n")
    diff = UnifiedDiff(prev_lines, curr_lines)
    data = {
        "version": curr_usdm.study_version(),
        "version_id": id,
        "diff": diff.to_html(),
    }
    return templates.TemplateResponse(
        request, "study_versions/diff.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/summary",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_summary(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = {"id": version_id, "study_design_id": study_design_id, "m11": usdm.m11}
    return templates.TemplateResponse(
        request, "study_designs/summary.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/overallParameters",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_o_parameters(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.study_design_overall_parameters(study_design_id)
    # print(f"OVERALL SUMMARY DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/overall_parameters.html",
        {"user": user, "data": data},
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/designParameters",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_d_parameters(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.study_design_design_parameters(study_design_id)
    # print(f"DESIGN PARAMETERS DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/design_parameters.html",
        {"user": user, "data": data},
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/schema",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_schema(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.study_design_schema(study_design_id)
    # print(f"SCHEMA DATA: {data}")
    return templates.TemplateResponse(
        request, "study_designs/partials/schema.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/interventions",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_interventions(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.study_design_interventions(study_design_id)
    # print(f"INTERVENTION DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/interventions.html",
        {"user": user, "data": data},
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/estimands",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_estimands(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.study_design_estimands(study_design_id)
    # print(f"ESTIMAND DATA: {data}")
    return templates.TemplateResponse(
        request, "study_designs/partials/estimands.html", {"user": user, "data": data}
    )


@app.get("/versions/{id}/safety", dependencies=[Depends(protect_endpoint)])
async def get_version_safety(
    request: Request, id: int, session: Session = Depends(get_db)
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(id, session)
    data = {
        "version": usdm.study_version(),
        "endpoints": User.endpoints_page(1, 100, user.id, session),
    }
    # print(f"VERSION SUMMARY DATA: {data}")
    return templates.TemplateResponse(
        request, "study_versions/safety.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/safety",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_safety(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = {"id": version_id, "study_design_id": study_design_id, "m11": usdm.m11}
    return templates.TemplateResponse(
        request, "study_designs/safety.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/aeSpecialInterest",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_ae_special_interest(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.adverse_events_special_interest(study_design_id)
    # print(f"AE SPECIAL INTEREST DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/ae_special_interest.html",
        {"user": user, "data": data},
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/safetyAssessments",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_safety_assessments(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.safety_assessments(study_design_id)
    # print(f"SAFETY ASSESSMENT DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/safety_assessments.html",
        {"user": user, "data": data},
    )


@app.get("/versions/{id}/statistics", dependencies=[Depends(protect_endpoint)])
async def get_version_statistics(
    request: Request, id: int, session: Session = Depends(get_db)
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(id, session)
    data = {
        "version": usdm.study_version(),
        "endpoints": User.endpoints_page(1, 100, user.id, session),
    }
    # print(f"VERSION SUMMARY DATA: {data}")
    return templates.TemplateResponse(
        request, "study_versions/statistics.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/statistics",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_statistics(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = {"id": version_id, "study_design_id": study_design_id, "m11": usdm.m11}
    return templates.TemplateResponse(
        request, "study_designs/statistics.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/sampleSize",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_sample_size(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.sample_size(study_design_id)
    # print(f"SAMPLE SIZE DATA: {data}")
    return templates.TemplateResponse(
        request, "study_designs/partials/sample_size.html", {"user": user, "data": data}
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/analysisSets",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_analysis_sets(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.analysis_sets(study_design_id)
    # print(f"ANALYSIS SETS DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/analysis_sets.html",
        {"user": user, "data": data},
    )


@app.get(
    "/versions/{version_id}/studyDesigns/{study_design_id}/analysisObjective",
    dependencies=[Depends(protect_endpoint)],
)
async def get_study_design_analysis_obj(
    request: Request,
    version_id: int,
    study_design_id: str,
    session: Session = Depends(get_db),
):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(version_id, session)
    data = usdm.analysis_objectives(study_design_id)
    # print(f"ANALYSIS OBJECTIVES DATA: {data}")
    return templates.TemplateResponse(
        request,
        "study_designs/partials/analysis_objective.html",
        {"user": user, "data": data},
    )


@app.get("/versions/{id}/export/fhir", dependencies=[Depends(protect_endpoint)])
async def export_fhir(request: Request, id: int, session: Session = Depends(get_db)):
    user, _present_in_db = user_details(request, session)
    usdm = USDMJson(id, session)
    application_logger.info("FHIR (PRISM3) export requested")
    full_path, filename, media_type = usdm.fhir()
    if full_path:
        return FileResponse(path=full_path, filename=filename, media_type=media_type)
    else:
        return templates.TemplateResponse(
            request,
            "errors/error.html",
            {
                "user": user,
                "data": {"error": f"Error encountered exporting study with id '{id}'."},
            },
        )


def _transmit_error(request: Request, user, message: str):
    return templates.TemplateResponse(
        request, "errors/error.html", {"user": user, "data": {"error": message}}
    )


# Declared before the '{endpoint_id}' route so 'default' is not parsed as an id.
@app.get("/versions/{id}/transmit/default", dependencies=[Depends(protect_endpoint)])
async def version_transmit_default(
    request: Request,
    id: int,
    session: Session = Depends(get_db),
):
    """Send the M11 FHIR message to the default FHIR server (FHIR_SERVER_URL)."""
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
    application_logger.info("FHIR (PRISM3) message tx to default server requested")
    run_fhir_m11_transmit(id, None, user)
    return RedirectResponse(f"/versions/{id}/summary")


@app.get(
    "/versions/{id}/transmit/{endpoint_id}", dependencies=[Depends(protect_endpoint)]
)
async def version_transmit(
    request: Request,
    id: int,
    endpoint_id: int,
    session: Session = Depends(get_db),
):
    """Send the M11 FHIR message to one of the current user's endpoints."""
    user, _present_in_db = user_details(request, session)
    if not transmit_role_enabled(request):
        return _transmit_error(
            request, user, "User is not authorised to transmit FHIR messages."
        )
    if not Endpoint.find_for_user(endpoint_id, user.id, session):
        return _transmit_error(
            request, user, f"Endpoint '{endpoint_id}' is not available to this user."
        )
    application_logger.info("FHIR (PRISM3) message tx requested")
    run_fhir_m11_transmit(id, endpoint_id, user)
    return RedirectResponse(f"/versions/{id}/summary")


@app.get("/versions/{id}/export/json", dependencies=[Depends(protect_endpoint)])
async def export_json(request: Request, id: int, session: Session = Depends(get_db)):
    user, _present_in_db = user_details(request, session)
    application_logger.info("EXPORT JSON")
    usdm = USDMJson(id, session)
    full_path, filename, media_type = usdm.json()
    if full_path:
        response = FileResponse(
            path=full_path, filename=filename, media_type=media_type
        )
        response.headers["Cache-Control"] = "no-store"
        return response
    else:
        return templates.TemplateResponse(
            request,
            "errors/error.html",
            {
                "user": user,
                "data": {"error": "Error downloading the requested JSON file"},
            },
        )


@app.get("/database/clean", dependencies=[Depends(protect_endpoint)])
async def database_clean(request: Request, session: Session = Depends(get_db)):
    user, _present_in_db = user_details(request, session)
    if admin_role_enabled(request):
        database_managr = DBM(session)
        database_managr.clear_all()
        application_logger.info(f"User '{user.id}', '{user.email} cleared the database")
    else:
        # Error here
        application_logger.warning(
            f"User '{user.id}', '{user.email} attempted to clear the database!"
        )
    return RedirectResponse("/index")


@app.get("/database/debug", dependencies=[Depends(protect_endpoint)])
async def database_debug(request: Request, session: Session = Depends(get_db)):
    user, _present_in_db = user_details(request, session)
    if admin_role_enabled(request):
        data = {}
        data["users"] = json.dumps(User.debug(session), indent=2)
        data["studies"] = json.dumps(Study.debug(session), indent=2)
        data["versions"] = json.dumps(Version.debug(session), indent=2)
        data["imports"] = json.dumps(FileImport.debug(session), indent=2)
        data["endpoints"] = json.dumps(Endpoint.debug(session), indent=2)
        data["user_endpoints"] = json.dumps(UserEndpoint.debug(session), indent=2)
        response = templates.TemplateResponse(
            request, "database/debug.html", {"user": user, "data": data}
        )
        return response
    else:
        await connection_manager.error("Operation request denied", str(user.id))
        application_logger.error(
            f"User with id '{user.id}', email '{user.email}' attempted to debug the database!"
        )
        return RedirectResponse(
            f"/users/{user.id}/show", status_code=status.HTTP_303_SEE_OTHER
        )


@app.patch("/debug", dependencies=[Depends(protect_endpoint)])
async def debug_level(
    request: Request, level: str = "INFO", session: Session = Depends(get_db)
):
    user, _present_in_db = user_details(request, session)
    if admin_role_enabled(request) and level.upper() in ["DEBUG", "INFO"]:
        level = (
            application_logger.DEBUG
            if level.upper() == "DEBUG"
            else application_logger.INFO
        )
        application_logger.set_level(level)
        return templates.TemplateResponse(
            request,
            "users/partials/debug.html",
            {
                "user": user,
                "data": {"debug": {"level": application_logger.get_level_str()}},
            },
        )
    else:
        await connection_manager.error("Operation request denied", str(user.id))
        application_logger.error(
            f"User with id '{user.id}', email '{user.email}' attempted to change debug level!"
        )
        return templates.TemplateResponse(
            request,
            "users/partials/debug.html",
            {
                "user": user,
                "data": {"debug": {"level": application_logger.get_level_str()}},
            },
        )


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/")
