"""Turns notices into tagged PDFs (PDF/UA-1) and seals them."""

import io
import logging
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)
ALLOWED_FILES = {"fonts/atkinson-next.woff2"}


def _fetcher():
    """Text comes from people. The PDF may load our font and nothing else, no file and no address."""
    from weasyprint.urls import FatalURLFetchingError, URLFetcher, URLFetcherResponse

    class FontOnly(URLFetcher):
        def fetch(self, url, headers=None):
            name = url.removeprefix("gemeindeweb:")
            if name not in ALLOWED_FILES:
                raise FatalURLFetchingError(f"Blocked: {url}")
            return URLFetcherResponse(url, Path(finders.find(name)).read_bytes(), {"Content-Type": "font/woff2"})

    return FontOnly()


def render(template, context):
    # Imported here: it takes a second, and most processes never need it.
    from weasyprint import HTML

    html = render_to_string(template, context)
    return HTML(string=html, base_url="gemeindeweb:", url_fetcher=_fetcher()).write_pdf(
        pdf_variant="pdf/ua-1", pdf_tags=True
    )


@lru_cache(maxsize=1)
def _signer(path, password):
    from pyhanko.sign import signers

    signer = signers.SimpleSigner.load_pkcs12(path, passphrase=password.encode() or None)
    if signer is None:
        raise ValueError("The certificate cannot be opened. Check SEAL_FILE and SEAL_PASSWORD.")
    return signer


def can_seal():
    return bool(settings.SEAL_FILE)


def seal(content, reason):
    """Returns the sealed PDF and the name in the certificate. Without a certificate the PDF stays as it is."""
    if not can_seal():
        return content, ""
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import signers
    from pyhanko.sign.fields import MDPPerm, SigSeedSubFilter
    from pyhanko.sign.timestamps import HTTPTimeStamper

    signer = _signer(settings.SEAL_FILE, settings.SEAL_PASSWORD)
    meta = signers.PdfSignatureMetadata(
        field_name="Siegel",
        reason=reason,
        subfilter=SigSeedSubFilter.PADES,
        certify=True,
        docmdp_permissions=MDPPerm.NO_CHANGES,
    )
    stamper = HTTPTimeStamper(settings.SEAL_TIMESTAMP_URL) if settings.SEAL_TIMESTAMP_URL else None
    out = io.BytesIO()
    signers.PdfSigner(meta, signer=signer, timestamper=stamper).sign_pdf(
        IncrementalPdfFileWriter(io.BytesIO(content)), output=out
    )
    return out.getvalue(), signer.signing_cert.subject.native.get("common_name", "")
