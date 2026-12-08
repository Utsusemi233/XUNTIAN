"""Narrow exchange-hosted listing-date supplements, never trade status.

Reparse the hash-bound PDF page, not caller-provided code/date assertions.
Only reviewed SSE PDF history, SZSE IPO HTML and SZSE new-listings tables are supported.
Local receipt hashes bind bytes; they are not independent vendor notarization.
"""
import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
from io import BytesIO
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse
from urllib.parse import parse_qs
import zipfile
import xml.etree.ElementTree as ET

from pypdf import PdfReader, __version__ as pdf_parser_version
from pypdf.errors import PdfReadError
from .input_paths import resolve_input_path

POLICY = "SSE_LISTING_HISTORY_PDF_V1"
SZSE_POLICY = "SZSE_IPO_ANNOUNCEMENT_HTML_V1"
SZSE_TABLE_POLICY = "SZSE_MONTHLY_NEW_LISTINGS_HTML_V1"
SZSE_XLSX_POLICY = "SZSE_A_LIST_XLSX_V1"


def _szse_xlsx_listing_row(raw, code, name):
    """Read three reviewed columns, with bounded in-memory XLSX parsing."""
    ns={"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        info=archive.infolist()
        if (len(info)>40 or len({i.filename for i in info})!=len(info) or
            sum(i.file_size for i in info)>8_000_000 or any(i.file_size>6_000_000 for i in info)):
            raise ValueError("OFFICIAL_LISTING_XLSX_BOUNDS_EXCEEDED")
        def xml(path):
            data=archive.read(path)
            if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
                raise ValueError("OFFICIAL_LISTING_XLSX_DTD_UNSUPPORTED")
            return ET.fromstring(data)
        strings=[]
        if "xl/sharedStrings.xml" in archive.namelist():
            strings=["".join(x.itertext()) for x in xml("xl/sharedStrings.xml").findall("s:si",ns)]
        root=xml("xl/worksheets/sheet1.xml")
    def row_values(row):
        values={}
        for cell in row.findall("s:c",ns):
            m=re.fullmatch(r"([A-Z]+)([1-9]\d*)",cell.get("r",""))
            if not m or m[2]!=row.get("r") or m[1] in values:
                raise ValueError("OFFICIAL_LISTING_XLSX_CELL_IDENTITY_INVALID")
            if m[1] not in ("E","F","G"):
                continue
            if cell.find("s:f",ns) is not None:
                raise ValueError("OFFICIAL_LISTING_XLSX_FORMULA_UNSUPPORTED")
            kind=cell.get("t")
            if kind=="inlineStr":
                inline=cell.find("s:is",ns)
                if inline is None:raise ValueError("OFFICIAL_LISTING_XLSX_STRING_REQUIRED")
                value="".join(inline.itertext())
            elif kind=="s":
                value=cell.findtext("s:v",default="",namespaces=ns)
                if not value.isdigit() or int(value)>=len(strings):
                    raise ValueError("OFFICIAL_LISTING_XLSX_SHARED_STRING_INVALID")
                value=strings[int(value)]
            else:
                raise ValueError("OFFICIAL_LISTING_XLSX_TEXT_COLUMNS_REQUIRED")
            values[m[1]]=unicodedata.normalize("NFKC",re.sub(r"\s+","",value))
        return values
    rows=root.findall("s:sheetData/s:row",ns)
    if not rows or row_values(rows[0])!={"E":"A股代码","F":"A股简称","G":"A股上市日期"}:
        raise ValueError("OFFICIAL_LISTING_XLSX_COLUMNS_UNSUPPORTED")
    matches=[]
    for row in rows[1:]:
        values=row_values(row)
        if values.get("E")==code[:6]:matches.append((row.get("r"),values))
    if len(matches)!=1:raise ValueError("OFFICIAL_LISTING_TABLE_SECURITY_NOT_UNIQUE")
    number,values=matches[0]
    expected=unicodedata.normalize("NFKC",re.sub(r"\s+","",name or ""))
    if not expected or values.get("F")!=expected:
        raise ValueError("OFFICIAL_LISTING_CONTENT_SECURITY_MISMATCH")
    return listing_date(values.get("G")),int(number),expected


def szse_a_list_listing(record,code,name,day,obtained_at):
    if record.get("sourceFormat")!=SZSE_XLSX_POLICY or record.get("httpStatus")!=200:
        raise ValueError("OFFICIAL_LISTING_SOURCE_FORMAT_OR_HTTP_UNSUPPORTED")
    url=urlparse(record.get("url",""))
    if (url.scheme!="https" or url.netloc!="www.szse.cn" or url.path!="/api/report/ShowReport" or url.fragment or
        parse_qs(url.query,keep_blank_values=True)!={"SHOWTYPE":["xlsx"],"CATALOGID":["1110"],"TABKEY":["tab1"]}):
        raise ValueError("OFFICIAL_LISTING_SOURCE_URL_UNSUPPORTED")
    if not re.fullmatch(r"(?:00\d{4}|30[01]\d{3})\.SZ",code):
        raise ValueError("OFFICIAL_LISTING_SECURITY_SCOPE_UNSUPPORTED")
    def bound_file(ref,limit):
        if not isinstance(ref,dict) or set(ref)!={"path","sha256"}:
            raise ValueError("OFFICIAL_LISTING_RAW_FILE_AND_HASH_REQUIRED")
        path=resolve_input_path(ref["path"])
        if path.stat().st_size>limit:raise ValueError("OFFICIAL_LISTING_FILE_TOO_LARGE")
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=ref["sha256"]:
            raise ValueError("OFFICIAL_LISTING_RAW_HASH_MISMATCH")
        return path,data
    file,raw=bound_file(record.get("rawResponseFile"),2_000_000)
    sha=hashlib.sha256(raw).hexdigest()
    if record.get("rawEntitySha256")!=sha:raise ValueError("OFFICIAL_LISTING_RAW_HASH_MISMATCH")
    capture_path,capture_raw=bound_file(record.get("provenanceCapture"),100_000)
    capture=json.loads(capture_raw.decode("utf-8-sig"))
    original=datetime.fromisoformat(capture["completedAt"].replace("Z","+00:00"))
    if (capture.get("url")!=record["url"] or capture.get("httpStatus")!=200 or
        capture.get("bodySha256")!=sha or resolve_input_path(capture.get("bodyPath",""))!=file or
        original.utcoffset() is None or original>obtained_at or record.get("originalCaptureCompletedAt")!=capture["completedAt"]):
        raise ValueError("OFFICIAL_LISTING_CAPTURE_PROVENANCE_MISMATCH")
    listed,row,expected=_szse_xlsx_listing_row(raw,code,name)
    if listed>day or listed>original.astimezone(obtained_at.tzinfo).date().isoformat():
        raise ValueError("LISTING_DATE_AFTER_EVALUATION_OR_CAPTURE_DAY")
    return dict(listingDate=listed,code=code,name=expected,sourceURL=record["url"],path=str(file.resolve()),
                sha256=sha,policy=SZSE_XLSX_POLICY,parserVersion="STDLIB_XLSX_TEXT_EFG_V1",sourceRow=row,
                originalCaptureCompletedAt=capture["completedAt"],provenanceCapturePath=str(capture_path),
                scope="HISTORICAL_LISTING_DATE_AND_NAME_BINDING_ONLY_NOT_CURRENT_TRADABILITY")


class _VisibleHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[];self.skip=0

    def handle_starttag(self,tag,attrs):
        if tag in ("script","style"):self.skip+=1

    def handle_endtag(self,tag):
        if tag in ("script","style"):self.skip=max(0,self.skip-1)

    def handle_data(self,data):
        if not self.skip:self.parts.append(data)


class _ListingRows(_VisibleHTML):
    def __init__(self):
        super().__init__();self.rows=[];self.row=None;self.cell=None

    def handle_starttag(self,tag,attrs):
        super().handle_starttag(tag,attrs)
        if tag=="tr":self.row=[]
        if tag in ("td","th") and self.row is not None:self.cell=[]

    def handle_endtag(self,tag):
        if tag in ("td","th") and self.cell is not None:
            self.row.append(unicodedata.normalize("NFKC",re.sub(r"\s+","","".join(self.cell))));self.cell=None
        if tag=="tr" and self.row is not None:self.rows.append(self.row);self.row=None
        super().handle_endtag(tag)

    def handle_data(self,data):
        super().handle_data(data)
        if not self.skip and self.cell is not None:self.cell.append(data)


def szse_new_listings(record,code,name,day,obtained_at):
    """Use the actual first-listing-day display name; never strip -U/-W/-UW."""
    if record.get("sourceFormat")!=SZSE_TABLE_POLICY or record.get("httpStatus")!=200:
        raise ValueError("OFFICIAL_LISTING_SOURCE_FORMAT_OR_HTTP_UNSUPPORTED")
    url=urlparse(record.get("url",""));path=re.fullmatch(r"/www/market/periodical/month/W0(\d{8})\d+\.html",url.path)
    if url.scheme!="https" or url.netloc!="docs.static.szse.cn" or url.query or url.fragment or not path:
        raise ValueError("OFFICIAL_LISTING_SOURCE_URL_UNSUPPORTED")
    if not re.fullmatch(r"(?:300|301)\d{3}\.SZ",code):raise ValueError("OFFICIAL_LISTING_SECURITY_SCOPE_UNSUPPORTED")
    document_day=listing_date(path[1])
    if document_day>day:raise ValueError("OFFICIAL_LISTING_DOCUMENT_AFTER_EVALUATION_DAY")
    if document_day>obtained_at.date().isoformat():raise ValueError("OFFICIAL_LISTING_RECEIPT_BEFORE_DOCUMENT_DATE")
    ref=record.get("rawResponseFile")
    if not isinstance(ref,dict) or set(ref)!={"path","sha256"}:raise ValueError("OFFICIAL_LISTING_RAW_FILE_AND_HASH_REQUIRED")
    file=resolve_input_path(ref["path"])
    if file.stat().st_size>2_000_000:raise ValueError("OFFICIAL_LISTING_FILE_TOO_LARGE")
    raw=file.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    if sha!=ref["sha256"] or sha!=record.get("rawEntitySha256"):raise ValueError("OFFICIAL_LISTING_RAW_HASH_MISMATCH")
    encoding="utf-8-sig"
    try:text=raw.decode(encoding)
    except UnicodeDecodeError:
        encoding="gb18030"
        try:text=raw.decode(encoding)
        except UnicodeDecodeError as exc:raise ValueError("OFFICIAL_LISTING_HTML_ENCODING_UNSUPPORTED") from exc
    parser=_ListingRows();parser.feed(text)
    visible=unicodedata.normalize("NFKC",re.sub(r"\s+","","".join(parser.parts)))
    month=re.search(r"新上市证券NEWLYLISTEDSECURITIES-\((\d{4})\.(\d{2})\)",visible)
    if not month or "上市首日市场表现TradingRecordontheFirstListingDay" not in visible:
        raise ValueError("OFFICIAL_LISTING_TABLE_CAPTION_UNSUPPORTED")
    if not any(len(r)>=6 and r[0]=="代码Code" and r[1]=="证券简称Securities" and r[5]=="上市日期ListingDate" for r in parser.rows):
        raise ValueError("OFFICIAL_LISTING_TABLE_COLUMNS_UNSUPPORTED")
    rows=[r for r in parser.rows if len(r)==10 and r[0]==code[:6]]
    if len(rows)!=1:raise ValueError("OFFICIAL_LISTING_TABLE_SECURITY_NOT_UNIQUE")
    row=rows[0];expected=unicodedata.normalize("NFKC",re.sub(r"\s+","",name or ""))
    if not expected or row[1] not in (expected,"N"+expected):raise ValueError("OFFICIAL_LISTING_CONTENT_SECURITY_MISMATCH")
    try:listed=datetime.strptime(row[5],"%Y/%m/%d").date().isoformat()
    except ValueError as exc:raise ValueError("OFFICIAL_LISTING_DATE_INVALID") from exc
    if listed[:7]!=month[1]+"-"+month[2]:raise ValueError("OFFICIAL_LISTING_TABLE_MONTH_MISMATCH")
    if listed>day or listed>document_day:raise ValueError("LISTING_DATE_AFTER_EVALUATION_OR_DOCUMENT_DAY")
    return dict(listingDate=listed,code=code,name=expected,sourceDisplayName=row[1],sourceURL=record["url"],
                nameBinding="EXACT" if row[1]==expected else "EXACT_N_PREFIX_IN_FIRST_LISTING_DAY_TABLE",
                documentDateFromURL=document_day,path=str(file.resolve()),sha256=sha,policy=SZSE_TABLE_POLICY,
                parserVersion="HTMLParser_TABLE_V1",parserEncoding=encoding,
                scope="HISTORICAL_LISTING_DATE_AND_NAME_BINDING_ONLY_NOT_CURRENT_TRADABILITY")


def szse_ipo_listing(record,code,name,day,obtained_at):
    if record.get("sourceFormat")!=SZSE_POLICY or record.get("httpStatus")!=200:
        raise ValueError("OFFICIAL_LISTING_SOURCE_FORMAT_OR_HTTP_UNSUPPORTED")
    url=urlparse(record.get("url",""))
    path=re.fullmatch(r"/disclosure/notice/company/t(\d{8})_\d+\.html",url.path)
    if url.scheme!="https" or url.netloc!="www.szse.cn" or url.query or url.fragment or not path:
        raise ValueError("OFFICIAL_LISTING_SOURCE_URL_UNSUPPORTED")
    if not re.fullmatch(r"(?:300|301)\d{3}\.SZ",code):
        raise ValueError("OFFICIAL_LISTING_URL_SECURITY_MISMATCH")
    document_day=listing_date(path[1])
    if document_day>day:raise ValueError("OFFICIAL_LISTING_DOCUMENT_AFTER_EVALUATION_DAY")
    if document_day>obtained_at.date().isoformat():raise ValueError("OFFICIAL_LISTING_RECEIPT_BEFORE_DOCUMENT_DATE")
    ref=record.get("rawResponseFile")
    if not isinstance(ref,dict) or set(ref)!={"path","sha256"}:raise ValueError("OFFICIAL_LISTING_RAW_FILE_AND_HASH_REQUIRED")
    file=resolve_input_path(ref["path"])
    if file.stat().st_size>2_000_000:raise ValueError("OFFICIAL_LISTING_FILE_TOO_LARGE")
    raw=file.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    if sha!=ref["sha256"] or sha!=record.get("rawEntitySha256"):raise ValueError("OFFICIAL_LISTING_RAW_HASH_MISMATCH")
    try:
        parser=_VisibleHTML();parser.feed(raw.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:raise ValueError("OFFICIAL_LISTING_HTML_ENCODING_UNSUPPORTED") from exc
    text=unicodedata.normalize("NFKC",re.sub(r"\s+","","".join(parser.parts)))
    pattern=(r"人民币普通股股票将于(\d{4})年(\d{1,2})月(\d{1,2})日在本所创业板上市[。.]"
             r"证券简称为[“\"]([^”\"]+)[”\"][,，]证券代码为[“\"](\d{6})[”\"]")
    matches=re.findall(pattern,text)
    if len(matches)!=1:raise ValueError("OFFICIAL_LISTING_EXACT_SENTENCE_NOT_UNIQUE")
    year,month,dom,short_name,source_code=matches[0]
    expected_name=unicodedata.normalize("NFKC",re.sub(r"\s+","",name or ""))
    if source_code+".SZ"!=code or not expected_name or short_name!=expected_name:
        raise ValueError("OFFICIAL_LISTING_CONTENT_SECURITY_MISMATCH")
    try:listed=date(int(year),int(month),int(dom)).isoformat()
    except ValueError as exc:raise ValueError("OFFICIAL_LISTING_DATE_INVALID") from exc
    if listed>day:raise ValueError("LISTING_DATE_AFTER_EVALUATION_DAY")
    return dict(listingDate=listed,code=code,name=short_name,sourceURL=record["url"],documentDateFromURL=document_day,
                path=str(file.resolve()),sha256=sha,policy=SZSE_POLICY,parserVersion="HTMLParser_UTF8_V1",
                scope="HISTORICAL_LISTING_DATE_ONLY_NOT_CURRENT_TRADABILITY")


def official_listing(record,code,name,day,obtained_at):
    if record.get("sourceFormat")==SZSE_XLSX_POLICY:return szse_a_list_listing(record,code,name,day,obtained_at)
    if record.get("sourceFormat")==SZSE_TABLE_POLICY:return szse_new_listings(record,code,name,day,obtained_at)
    if record.get("sourceFormat")==SZSE_POLICY:return szse_ipo_listing(record,code,name,day,obtained_at)
    return sse_historical_listing(record,code,name,day,obtained_at)


def listing_date(value):
    if value is None or value == "":
        raise ValueError("LISTING_DATE_MISSING_SUPPLEMENT_REQUIRED")
    if not isinstance(value, str) or not re.fullmatch(r"(?:\d{4}-\d{2}-\d{2}|\d{8})", value):
        raise ValueError("LISTING_DATE_INVALID")
    try:
        return datetime.strptime(value.replace("-", ""), "%Y%m%d").date().isoformat()
    except ValueError as exc:
        raise ValueError("LISTING_DATE_INVALID") from exc


def sse_historical_listing(record, code, name, day, obtained_at):
    if record.get("sourceFormat") != POLICY or record.get("httpStatus") != 200:
        raise ValueError("OFFICIAL_LISTING_SOURCE_FORMAT_OR_HTTP_UNSUPPORTED")
    url = urlparse(record.get("url", ""))
    path = re.fullmatch(r"/stock/disclosure/announcement/c/(\d{6})/(\d{6})_(\d{8})_[A-Za-z0-9]+\.pdf", url.path)
    if (url.scheme != "https" or url.netloc != "static.sse.com.cn" or url.query or url.fragment or not path):
        raise ValueError("OFFICIAL_LISTING_SOURCE_URL_UNSUPPORTED")
    if code != path[2]+".SH" or path[1] != path[3][:6]:
        raise ValueError("OFFICIAL_LISTING_URL_SECURITY_MISMATCH")
    document_day = listing_date(path[3])
    if document_day > day:
        raise ValueError("OFFICIAL_LISTING_DOCUMENT_AFTER_EVALUATION_DAY")
    if document_day > obtained_at.date().isoformat():
        raise ValueError("OFFICIAL_LISTING_RECEIPT_BEFORE_DOCUMENT_DATE")
    ref = record.get("rawResponseFile")
    if not isinstance(ref, dict) or set(ref) != {"path", "sha256"}:
        raise ValueError("OFFICIAL_LISTING_RAW_FILE_AND_HASH_REQUIRED")
    file = resolve_input_path(ref["path"])
    if file.stat().st_size > 8_000_000:
        raise ValueError("OFFICIAL_LISTING_FILE_TOO_LARGE")
    raw = file.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if sha != ref["sha256"] or sha != record.get("rawEntitySha256"):
        raise ValueError("OFFICIAL_LISTING_RAW_HASH_MISMATCH")
    if not raw.startswith(b"%PDF-"):
        raise ValueError("OFFICIAL_LISTING_PDF_REQUIRED")
    page = record.get("evidencePage")
    try:
        pdf = PdfReader(BytesIO(raw), strict=True)
        if type(page) is not int or not 1 <= page <= len(pdf.pages) <= 300:
            raise ValueError("OFFICIAL_LISTING_PAGE_UNSUPPORTED")
        text = unicodedata.normalize("NFKC", re.sub(r"\s+", "", pdf.pages[page-1].extract_text() or ""))
    except PdfReadError as exc:
        raise ValueError("OFFICIAL_LISTING_PDF_UNREADABLE") from exc
    pattern = (r"发行的A股股票于(\d{4})年(\d{1,2})月(\d{1,2})日在上海证券交易所(?:科创板)?上市[，,]"
               r"证券简称[“\"]([^”\"]+)[”\"][，,]证券代码[“\"](\d{6})[”\"]")
    matches = re.findall(pattern, text)
    if len(matches) != 1:
        raise ValueError("OFFICIAL_LISTING_EXACT_SENTENCE_NOT_UNIQUE")
    year, month, day_of_month, short_name, source_code = matches[0]
    expected_name = unicodedata.normalize("NFKC", re.sub(r"\s+", "", name or ""))
    if source_code+".SH" != code or not expected_name or short_name != expected_name:
        raise ValueError("OFFICIAL_LISTING_CONTENT_SECURITY_MISMATCH")
    try:
        listed = date(int(year), int(month), int(day_of_month)).isoformat()
    except ValueError as exc:
        raise ValueError("OFFICIAL_LISTING_DATE_INVALID") from exc
    if listed > day or listed > document_day:
        raise ValueError("LISTING_DATE_AFTER_EVALUATION_OR_DOCUMENT_DAY")
    return dict(listingDate=listed, code=code, name=short_name, sourceURL=record["url"],
                documentDateFromURL=document_day, path=str(file.resolve()), sha256=sha, page=page,
                policy=POLICY, parserVersion="pypdf-"+pdf_parser_version,
                scope="HISTORICAL_LISTING_DATE_ONLY_NOT_CURRENT_TRADABILITY")
