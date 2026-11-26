"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT=Path(__file__).resolve().parents[1]

import core
import retrieval_local


def write_pdf(path,text='PDF profile material'):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject,DictionaryObject,NameObject
    writer=PdfWriter(); page=writer.add_blank_page(width=612,height=792)
    font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
    font_ref=writer._add_object(font)
    page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font_ref})})
    stream=DecodedStreamObject(); stream.set_data(f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'.encode('ascii'))
    page[NameObject('/Contents')]=writer._add_object(stream)
    with path.open('wb') as output:writer.write(output)


class ProfileMaterialLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.store=core.Store(self.root/'data'/'profile.sqlite3')
        self.folder_a=self.store.active_folder_id(); self.folder_b=self.store.save_folder('Implementation')

    def tearDown(self):self.temp.cleanup()

    def make_files(self):
        txt=self.root/'resume.txt'; txt.write_text('TXT_PROFILE_FACT',encoding='utf-8')
        md=self.root/'notes.md'; md.write_text('# MD_PROFILE_FACT',encoding='utf-8')
        csv=self.root/'vacancy.csv'; csv.write_text('term,value\nCSV_PROFILE_FACT,1',encoding='utf-8')
        from tests.test_docx_text import package
        docx=self.root/'experience.docx';package(docx,'<w:p><w:r><w:t>DOCX_PROFILE_FACT</w:t></w:r></w:p>')
        pdf=self.root/'bank.pdf'; write_pdf(pdf,'PDF_PROFILE_FACT')
        return [txt,md,csv,docx,pdf]

    def config(self,prompt,folder,banks,term,mode):
        return {'system_prompt':prompt,'knowledge_sources':[folder],'question_bank_ids':list(banks),'stt_terms':[term],
                'answer_settings':{'language':'Русский','points':'Без списка','template':'Коротко','length':'Коротко'},
                'model_routing':{'mode':mode}}

    def test_supported_files_are_persisted_in_explicit_folder(self):
        categories=['Резюме','Другие заметки','Вакансия','Опыт работы','Вопросы и ответы']
        with patch('retrieval_local.schedule_sync'):
            for path,category in zip(self.make_files(),categories):
                self.store.import_or_replace_document(path,category,self.folder_b)
        rows=self.store.docs_for_folder(self.folder_b)
        self.assertEqual(len(rows),5)
        self.assertTrue(all(row['file_name'] and row['file_size']>0 and row['parse_status']=='ready' for row in rows))
        self.assertIn('PDF_PROFILE_FACT','\n'.join(row['body'] for row in rows))
        reopened=core.Store(self.store.path)
        self.assertEqual({row['id'] for row in reopened.docs_for_folder(self.folder_b)},{row['id'] for row in rows})

    def test_replace_keeps_one_row_and_delete_removes_only_its_chunks(self):
        path=self.root/'experience.txt'; path.write_text('VERSION_ONE',encoding='utf-8')
        with patch('retrieval_local.schedule_sync'):
            doc_id,state=self.store.import_or_replace_document(path,'Опыт работы',self.folder_b)
            path.write_text('VERSION_TWO',encoding='utf-8')
            second,state2=self.store.import_or_replace_document(path,'Опыт работы',self.folder_b)
            other=self.store.save_doc('Другие заметки','Other','OTHER_TEXT',folder_id=self.folder_b)
        self.assertEqual((doc_id,state,second,state2),(doc_id,'created',doc_id,'updated'))
        self.assertEqual(len([row for row in self.store.docs_for_folder(self.folder_b) if row['title']=='experience']),1)
        with retrieval_local._connect(self.store) as db:
            for value in (doc_id,other):db.execute('INSERT INTO chunks VALUES (?,?,?,?,?,?,?)',(value,0,'test','hash','text','{}',np.ones(2,dtype=np.float32).tobytes()))
        self.store.delete(doc_id)
        with retrieval_local._connect(self.store) as db:
            ids={row[0] for row in db.execute('SELECT DISTINCT document_id FROM chunks')}
        self.assertNotIn(doc_id,ids); self.assertIn(other,ids)

    def test_profile_switch_changes_folder_banks_prompt_terms_and_model(self):
        bank_a=self.store.save_doc('Вопросы и ответы','Bank A','BANK_A',folder_id=self.folder_a)
        bank_b=self.store.save_doc('Вопросы и ответы','Bank B','BANK_B',folder_id=self.folder_b)
        self.store.save_doc('Другие заметки','A','ALPHA_PROFILE_ONLY',folder_id=self.folder_a)
        self.store.save_doc('Другие заметки','B','BETA_PROFILE_ONLY',folder_id=self.folder_b)
        profile_a=self.store.save_profile('A','Role A',config=self.config('PROMPT_A_TEST',self.folder_a,[bank_a],'TERM_A','local'))
        profile_b=self.store.save_profile('B','Role B',config=self.config('PROMPT_B_TEST',self.folder_b,[bank_b],'TERM_B','accurate'))
        self.store.activate_profile(profile_a)
        self.assertEqual({row['title'] for row in self.store.docs()},{'A','Bank A'})
        self.assertIn('PROMPT_A_TEST',core.messages(self.store,'test')[0][0]['content'])
        self.assertIn('TERM_A',core.transcription_prompt(self.store)); self.assertEqual(self.store.get('quality_mode'),'local')
        self.store.activate_profile(profile_b)
        self.assertEqual({row['title'] for row in self.store.docs()},{'B','Bank B'})
        prompt=core.messages(self.store,'test')[0][0]['content']
        self.assertIn('PROMPT_B_TEST',prompt); self.assertNotIn('PROMPT_A_TEST',prompt)
        self.assertIn('TERM_B',core.transcription_prompt(self.store)); self.assertEqual(self.store.get('quality_mode'),'accurate')

    def test_profile_update_restart_and_delete_preserves_materials(self):
        material=self.store.save_doc('Резюме','Persistent','KEEP_ME',folder_id=self.folder_b)
        profile=self.store.save_profile('Manager','Implementation manager',config=self.config('OLD',self.folder_b,[],'REST','local'))
        config=self.store.profile_config(profile); config['system_prompt']='NEW'
        self.store.save_profile('Manager updated','Implementation manager',profile_id=profile,config=config)
        reopened=core.Store(self.store.path)
        self.assertEqual(reopened.profile_config(profile)['system_prompt'],'NEW')
        fallback=reopened.save_profile('Fallback','Role',config=self.config('F',self.folder_a,[],'F','local'))
        reopened.activate_profile(fallback); reopened.delete_profile(profile)
        self.assertTrue(any(row['id']==material for row in reopened.all_docs()))

    def test_folder_used_by_profile_is_protected(self):
        self.store.save_profile('Manager','Role',config=self.config('P',self.folder_b,[],'T','local'))
        with self.assertRaisesRegex(ValueError,'используется профилем'):self.store.delete_folder(self.folder_b,True)

    def test_legacy_database_receives_material_metadata_without_data_loss(self):
        path=self.root/'legacy.sqlite3'; con=sqlite3.connect(path)
        con.executescript("CREATE TABLE documents(id INTEGER PRIMARY KEY,category TEXT,title TEXT,body TEXT); CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT); CREATE TABLE history(id INTEGER PRIMARY KEY,question TEXT,answer TEXT,sources TEXT,created TEXT); INSERT INTO documents VALUES(1,'Резюме','Legacy','FACT');")
        con.commit(); con.close()
        migrated=core.Store(path); row=migrated.all_docs()[0]
        self.assertEqual(row['body'],'FACT'); self.assertEqual(row['parse_status'],'ready'); self.assertTrue(row['created_at'])


if __name__=='__main__':unittest.main()
