"""Read the paragraph/table text Voxen needs, without native XML libraries.

Reads local OPC package parts only, never links, images or external resources.
WordprocessingML reference: https://learn.microsoft.com/office/open-xml/word/structure-of-a-wordprocessingml-document
"""
import posixpath
from pathlib import PurePosixPath
from zipfile import ZipFile
from defusedxml import ElementTree as XML

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R='{http://schemas.openxmlformats.org/package/2006/relationships}'
C='{http://schemas.openxmlformats.org/package/2006/content-types}'
OFFICE='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument'
DOCUMENT_TYPE='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
MAX_XML=32*1024*1024
MAX_TEXT=500_000

def joined(parts,separator):
    parts=list(parts)
    if sum(map(len,parts))+max(0,len(parts)-1)*len(separator)>MAX_TEXT:
        raise ValueError('В файле больше 500 000 символов. Разделите его на несколько файлов.')
    return separator.join(parts)

def read_xml(archive,name):
    info=archive.getinfo(name)
    if info.file_size>MAX_XML:raise ValueError('XML в DOCX слишком велик. Разделите документ.')
    if info.flag_bits&1:raise ValueError('DOCX защищён паролем.')
    with archive.open(info) as stream:body=stream.read(MAX_XML+1)
    if len(body)>MAX_XML:raise ValueError('XML в DOCX слишком велик.')
    return XML.fromstring(body,forbid_dtd=True)

def paragraph(element):
    pieces=[]
    for child in element:
        runs=list(child) if child.tag==W+'hyperlink' else [child]
        for run in runs:
            if run.tag!=W+'r':continue
            for item in run:
                if item.tag==W+'t':pieces.append(item.text or '')
                elif item.tag in (W+'tab',W+'ptab'):pieces.append('\t')
                elif item.tag==W+'cr':pieces.append('\n')
                elif item.tag==W+'br' and item.get(W+'type','textWrapping')=='textWrapping':pieces.append('\n')
                elif item.tag==W+'noBreakHyphen':pieces.append('-')
    return joined(pieces,'')

def table(element):
    lines=[];above={}
    for row in element.findall(W+'tr'):
        before=row.find(W+'trPr/'+W+'gridBefore')
        column=int(before.get(W+'val','0')) if before is not None else 0
        cells=[];current={}
        for cell in row.findall(W+'tc'):
            span=cell.find(W+'tcPr/'+W+'gridSpan');span=int(span.get(W+'val','1')) if span is not None else 1
            if not 1<=span<=10000:raise ValueError('Некорректная объединённая ячейка DOCX.')
            merge=cell.find(W+'tcPr/'+W+'vMerge')
            text=joined((paragraph(p) for p in cell.findall(W+'p')),'\n')
            if merge is not None and merge.get(W+'val','continue')=='continue':
                if column not in above:raise ValueError('Некорректное объединение строк DOCX.')
                text=above[column]
            if len(text)*span+sum(map(len,cells))+3*(len(cells)+span)>MAX_TEXT:
                raise ValueError('В файле больше 500 000 символов. Разделите его на несколько файлов.')
            cells.extend([text]*span)
            for i in range(span):current[column+i]=text
            column+=span
        lines.append(joined(cells,' | '));above=current
        if sum(map(len,lines))+len(lines)-1>MAX_TEXT:raise ValueError('В файле больше 500 000 символов.')
    return joined(lines,'\n')

def extract_docx(path):
    with ZipFile(path) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)):raise ValueError('Повторяющиеся части DOCX.')
        relationships=read_xml(archive,'_rels/.rels')
        links=[x for x in relationships if x.tag==R+'Relationship' and x.get('Type')==OFFICE]
        if len(links)!=1 or links[0].get('TargetMode')=='External':raise ValueError('Некорректный основной документ DOCX.')
        target=links[0].get('Target','')
        if not target or '\\' in target or ':' in target:raise ValueError('Недопустимый путь части DOCX.')
        target=posixpath.normpath(target.lstrip('/'))
        if target=='..' or target.startswith('../') or PurePosixPath(target).is_absolute():raise ValueError('Недопустимый путь части DOCX.')
        types=read_xml(archive,'[Content_Types].xml')
        if not any(x.tag==C+'Override' and x.get('PartName')=='/'+target and x.get('ContentType')==DOCUMENT_TYPE for x in types):
            raise ValueError('Файл не является документом DOCX.')
        document=read_xml(archive,target)
        body=document.find(W+'body')
        if document.tag!=W+'document' or body is None:raise ValueError('В DOCX не найден текст документа.')
        return joined((paragraph(x) if x.tag==W+'p' else table(x) for x in body if x.tag in (W+'p',W+'tbl')),'\n')
