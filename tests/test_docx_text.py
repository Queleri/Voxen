import tempfile
from pathlib import Path
import unittest
from zipfile import ZipFile,ZIP_DEFLATED,BadZipFile
from backend.docx_text import extract_docx,MAX_XML

W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
def package(path,body,target='word/document.xml',external=False):
    with ZipFile(path,'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="'+target+'"'+(' TargetMode="External"' if external else '')+'/></Relationships>')
        z.writestr('word/document.xml','<w:document xmlns:w="'+W+'"><w:body>'+body+'</w:body></w:document>')

class DocxTextTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'material.docx'
    def check(self,body,expected):
        package(self.path,body);self.assertEqual(extract_docx(self.path),expected)
    def test_unicode_paragraphs_and_runs(self):
        self.check('<w:p><w:r><w:t>Резюме </w:t></w:r><w:r><w:t>1С 😀</w:t></w:r></w:p><w:p/>','Резюме 1С 😀\n')
    def test_hyperlink_tabs_and_line_breaks(self):
        self.check('<w:p><w:hyperlink><w:r><w:t>Link</w:t></w:r></w:hyperlink><w:r><w:tab/><w:t>X</w:t><w:br/><w:t>Y</w:t><w:br w:type="page"/><w:cr/><w:t>Z</w:t></w:r></w:p>','Link\tX\nY\nZ')
    def test_table_order_and_paragraph_boundaries(self):
        self.check('<w:p><w:r><w:t>Before</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>C</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p><w:r><w:t>After</w:t></w:r></w:p>','Before\nA\nB | C\nAfter')
    def test_horizontal_merge_repeats_grid_cells(self):
        self.check('<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc></w:tr></w:tbl>','A | A')
    def test_vertical_merge_uses_original_cell_text(self):
        self.check('<w:tbl><w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc></w:tr><w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p/></w:tc></w:tr></w:tbl>','A\nA')
    def test_nested_tables_and_deleted_revision_keep_existing_semantics(self):
        self.check('<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Keep</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Nested</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:tc></w:tr></w:tbl><w:del><w:p><w:r><w:t>Deleted</w:t></w:r></w:p></w:del>','Keep')
    def test_external_main_part_rejected(self):
        package(self.path,'',target='https://example.invalid/secret',external=True)
        with self.assertRaises(ValueError):extract_docx(self.path)
    def test_parent_traversal_rejected(self):
        package(self.path,'',target='../word/document.xml')
        with self.assertRaises(ValueError):extract_docx(self.path)
    def test_entity_and_dtd_rejected(self):
        package(self.path,'')
        with ZipFile(self.path,'a') as z:z.writestr('evil.xml','<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///not-read">]><x>&secret;</x>')
        from backend.docx_text import read_xml
        from defusedxml.common import DefusedXmlException
        with ZipFile(self.path) as z,self.assertRaises(DefusedXmlException):read_xml(z,'evil.xml')
    def test_broken_zip_rejected(self):
        self.path.write_bytes(b'not a docx')
        with self.assertRaises(BadZipFile):extract_docx(self.path)
    def test_merged_cell_expansion_is_bounded(self):
        package(self.path,'<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="10000"/></w:tcPr><w:p><w:r><w:t>'+('A'*1000)+'</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
        with self.assertRaisesRegex(ValueError,'500 000'):extract_docx(self.path)
    def test_xml_expansion_limit(self):
        package(self.path,'')
        with ZipFile(self.path,'a',ZIP_DEFLATED) as z:z.writestr('too-big.xml',b' '* (MAX_XML+1))
        from backend.docx_text import read_xml
        with ZipFile(self.path) as z,self.assertRaisesRegex(ValueError,'слишком велик'):read_xml(z,'too-big.xml')
    def test_import_rollback_when_docx_is_corrupt(self):
        from backend.legacy.core import Store
        from backend.material_import import import_batch
        store=Store(Path(self.temp.name)/'qa.sqlite3');good=Path(self.temp.name)/'good.txt';good.write_text('GOOD')
        self.path.write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError,'отменён'):import_batch(store,[good,self.path],'Резюме',store.active_folder_id(),'copy')
        self.assertFalse(store.all_docs());self.assertFalse(list((store.path.parent/'originals').iterdir()))
