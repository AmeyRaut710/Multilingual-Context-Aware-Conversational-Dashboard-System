import os
import io
import asyncio
import unittest
from unittest.mock import patch
import json
import pandas as pd
import httpx
from app.main import app
from app.services.session_service import session_manager
from app.services.dataset_service import dataset_service
from app.services.dashboard_service import dashboard_service
from app.services.export_service import export_service
from app.services.language_service import language_service
from app.services.intent_service import intent_service
from app.services.validation_service import validation_service
from app.services.context_service import context_service
from app.services.ambiguity_service import ambiguity_service
from app.services.speech_service import speech_service

class ComprehensiveDashboardTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        cls.csv_path = os.path.join(repo_root, "sample_datasets", "superstore_sales.csv")
        cls.xlsx_path = os.path.join(repo_root, "sample_datasets", "retail_sales_multisheet.xlsx")
        
        with open(cls.csv_path, "rb") as f:
            cls.csv_bytes = f.read()

        with open(cls.xlsx_path, "rb") as f:
            cls.xlsx_bytes = f.read()

    def setUp(self):
        # Fresh session for each test
        self.session = session_manager.create_session("Test Analytics Session")

    def tearDown(self):
        session_manager.clear_session(self.session.session_id)

    # 1. Upload CSV
    def test_01_upload_csv(self):
        meta = dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        self.assertEqual(meta.total_rows, 500)
        self.assertGreaterEqual(meta.total_columns, 10)
        self.assertIn("Sales", [c.name for c in meta.columns])
        self.assertIn("Region", [c.name for c in meta.columns])
        self.assertEqual(len(meta.preview_rows), 15)

    # 2. Upload Excel
    def test_02_upload_excel(self):
        meta = dataset_service.process_file_bytes(self.xlsx_bytes, "retail_sales_multisheet.xlsx", self.session)
        self.assertEqual(meta.file_type, "xlsx")
        self.assertGreaterEqual(len(meta.sheet_names), 3)
        self.assertIn("Sales_2023", meta.sheet_names)
        self.assertIn("Category_Summary", meta.sheet_names)

    # 4. Create Bar Chart using Text
    def test_04_create_bar_chart(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        res = dashboard_service.process_command(self.session, "Create a bar chart of sales by region")
        self.assertTrue(res.success)
        self.assertEqual(len(self.session.charts), 1)
        chart = self.session.charts[0]
        self.assertEqual(chart.chart_type, "bar")
        self.assertEqual(chart.x_col, "Region")
        self.assertEqual(chart.y_col, "Sales")
        self.assertIn("data", chart.plotly_spec)

    # 5. Create Chart using Voice / Transcribe
    def test_05_speech_service_status(self):
        status = speech_service.get_status()
        self.assertIn("engine", status)
        self.assertIn("available", status)

    # 6. Create Multiple Charts without removing previous charts
    def test_06_create_multiple_charts(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        # Chart 1
        res1 = dashboard_service.process_command(self.session, "Create a bar chart of monthly sales")
        self.assertTrue(res1.success)
        self.assertEqual(len(self.session.charts), 1)

        # Chart 2
        res2 = dashboard_service.process_command(self.session, "Create a line chart of monthly profit")
        self.assertTrue(res2.success)
        self.assertEqual(len(self.session.charts), 2)
        
        # Both charts must exist with unique IDs
        self.assertNotEqual(self.session.charts[0].id, self.session.charts[1].id)
        self.assertEqual(self.session.charts[0].y_col, "Sales")
        self.assertEqual(self.session.charts[1].y_col, "Profit")

    # 7. Generate KPI Cards
    def test_07_generate_kpi_cards(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        res1 = dashboard_service.process_command(self.session, "Show total revenue")
        self.assertTrue(res1.success)
        self.assertEqual(len(self.session.kpis), 1)
        self.assertGreater(self.session.kpis[0].value, 0)

        res2 = dashboard_service.process_command(self.session, "Calculate average profit")
        self.assertTrue(res2.success)
        self.assertEqual(len(self.session.kpis), 2)
        self.assertEqual(self.session.kpis[1].agg, "avg")

    # 8 & 9. Modify Existing Chart and Identify using Conversation Context ("it")
    def test_08_09_context_resolution_and_modification(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        # Create Sales Bar Chart
        dashboard_service.process_command(self.session, "Create a bar chart of sales by region")
        # Create Profit Line Chart
        dashboard_service.process_command(self.session, "Create a line chart of monthly profit")
        self.assertEqual(len(self.session.charts), 2)
        
        # "Change it to a pie chart" should resolve "it" to the most recently created profit chart
        res3 = dashboard_service.process_command(self.session, "Change it to a pie chart")
        self.assertTrue(res3.success)
        self.assertEqual(len(self.session.charts), 2)  # Still 2 charts
        self.assertEqual(self.session.charts[1].chart_type, "pie")
        self.assertEqual(self.session.charts[0].chart_type, "bar")  # First chart untouched

    # 10 & 11. Ambiguity Detection & Clarification Questions
    def test_10_11_ambiguity_detection_and_clarification(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        dashboard_service.process_command(self.session, "Create a bar chart of sales by region")
        
        # Ambiguous command: "Show the top five" (metric is missing!)
        res = dashboard_service.process_command(self.session, "Show the top five")
        self.assertTrue(res.requires_clarification)
        self.assertIsNotNone(res.clarification)
        self.assertEqual(res.clarification.parameter_needed, "metric_col")
        self.assertIn("Sales", res.clarification.options)

        # Answer the clarification with "Sales"
        resume_res = dashboard_service.process_command(self.session, "Sales")
        self.assertTrue(resume_res.success)
        self.assertFalse(resume_res.requires_clarification)
        self.assertEqual(len(self.session.charts), 2)

    # 12. English Command
    def test_12_english_commands(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        res = dashboard_service.process_command(self.session, "Compare sales by region")
        self.assertTrue(res.success)
        self.assertEqual(res.detected_language, "English")

    # 13. Hindi Commands
    def test_13_hindi_commands(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        # Devanagari Hindi
        res = dashboard_service.process_command(self.session, "Monthly sales ka bar chart banao")
        self.assertTrue(res.success)
        self.assertEqual(res.detected_language, "Hinglish")
        
        res2 = dashboard_service.process_command(self.session, "कुल बिक्री दिखाओ")
        self.assertTrue(res2.success)
        self.assertEqual(res2.detected_language, "Hindi")

    # 14. Marathi Commands
    def test_14_marathi_commands(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        res1 = dashboard_service.process_command(self.session, "Monthly sales cha bar chart tayar kara")
        self.assertTrue(res1.success)
        self.assertEqual(res1.detected_language, "Marathi-English")
        
        res2 = dashboard_service.process_command(self.session, "एकूण विक्री दाखवा")
        self.assertTrue(res2.success)
        self.assertEqual(res2.detected_language, "Marathi")

    # 15. Code-mixed Commands (Hinglish & Marathi-English)
    def test_15_code_mixed_commands(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        res = dashboard_service.process_command(self.session, "Top 5 products by profit dikhao")
        self.assertTrue(res.success)
        self.assertEqual(self.session.charts[-1].top_n, 5)

    # 16. Validate Incorrect Column Names
    def test_16_validate_incorrect_column(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        valid, err = validation_service.validate_chart_request(
            x_col="NonExistentCol", y_col="Sales", chart_type="bar", agg="sum",
            available_columns=self.session.dataset_meta.columns
        )
        self.assertFalse(valid)
        self.assertIn("does not exist", err)

        # Non-numeric aggregation check
        valid_agg, err_agg = validation_service.validate_chart_request(
            x_col="Region", y_col="Category", chart_type="bar", agg="sum",
            available_columns=self.session.dataset_meta.columns
        )
        self.assertFalse(valid_agg)
        self.assertIn("not a numeric column", err_agg)

    # 17 & 18. Dashboard Filters and KPI Updates
    def test_17_18_filtering_and_kpi_update(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        # Create KPI
        dashboard_service.create_kpi(self.session, "Sales", "sum")
        initial_val = self.session.kpis[0].value
        self.assertGreater(initial_val, 0)

        # Apply Filter on Region == "West"
        dashboard_service.apply_filter(self.session, "Region", "West")
        filtered_val = self.session.kpis[0].value
        
        # Filtered sales must be strictly less than total sales across all regions
        self.assertLess(filtered_val, initial_val)
        self.assertGreater(filtered_val, 0)

        # Reset Filter
        dashboard_service.clear_filter(self.session)
        reset_val = self.session.kpis[0].value
        self.assertEqual(reset_val, initial_val)

    # 19 & 20. ZIP Export and Restoration
    def test_19_20_zip_export_and_restore(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        dashboard_service.create_chart(self.session, "bar", "Region", "Sales", title="Sales by Region")
        dashboard_service.create_kpi(self.session, "Sales", "sum")

        # Export ZIP
        zip_bytes = export_service.generate_zip_export(self.session)
        self.assertGreater(len(zip_bytes), 1000)

        # Restore into a brand new clean session
        new_session = session_manager.create_session("Restored Session")
        success, msg = export_service.restore_from_zip(zip_bytes, new_session)
        self.assertTrue(success)
        self.assertEqual(len(new_session.charts), 1)
        self.assertEqual(len(new_session.kpis), 1)
        self.assertEqual(new_session.charts[0].title, "Sales by Region")
        session_manager.clear_session(new_session.session_id)

    # 21 & 22. Standalone HTML Export and Offline Filter Verifications
    def test_21_22_standalone_html_export(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        dashboard_service.create_chart(self.session, "bar", "Region", "Sales")
        dashboard_service.create_kpi(self.session, "Sales", "sum")

        html = export_service.generate_standalone_html(self.session)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("rawData", html)
        self.assertIn("chartConfigs", html)
        self.assertIn("kpiConfigs", html)
        self.assertIn("function getFilteredData()", html)
        self.assertIn("Plotly.react", html)

    # 23. PDF Export
    def test_23_pdf_export(self):
        dataset_service.process_file_bytes(self.csv_bytes, "superstore_sales.csv", self.session)
        dashboard_service.create_chart(self.session, "bar", "Region", "Sales")
        dashboard_service.create_kpi(self.session, "Sales", "sum")

        pdf_bytes = export_service.generate_pdf_report(self.session)
        self.assertGreater(len(pdf_bytes), 2000)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    # 24. Clear Workspace Data
    def test_24_clear_workspace(self):
        sid = self.session.session_id
        self.assertIsNotNone(session_manager.get_session(sid))
        session_manager.clear_session(sid)
        self.assertIsNone(session_manager.get_session(sid))

class TestRegionAndStateSlicers(unittest.TestCase):
    """
    Test suite for dynamic, dependent Region and State slicers.
    Dataset: exactly 237 rows and 11 columns including Region and State.
    Command: "Add the slicer of Region and State"
    """
    def setUp(self):
        self.session = session_manager.create_session("Slicer Acceptance Test Session")
        
        # Build 237 rows x 11 columns dataset
        # Region -> State mapping:
        # West -> Maharashtra, Gujarat, Goa, Rajasthan
        # South -> Karnataka, Tamil Nadu, Kerala
        # North -> Delhi, Punjab, Haryana
        # East -> West Bengal, Odisha, Bihar
        regions_states = [
            ("West", "Maharashtra"),
            ("West", "Gujarat"),
            ("West", "Goa"),
            ("West", "Rajasthan"),
            ("South", "Karnataka"),
            ("South", "Tamil Nadu"),
            ("South", "Kerala"),
            ("North", "Delhi"),
            ("North", "Punjab"),
            ("North", "Haryana"),
            ("East", "West Bengal"),
            ("East", "Odisha"),
            ("East", "Bihar"),
        ]

        data = []
        for i in range(237):
            reg, st = regions_states[i % len(regions_states)]
            data.append({
                "Order_ID": f"ORD-{i+1:04d}",
                "Order_Date": f"2023-{(i%12)+1:02d}-{(i%28)+1:02d}",
                "Region": reg,
                "State": st,
                "City": f"City_{i%20}",
                "Category": "Technology" if i % 2 == 0 else "Furniture",
                "Sub_Category": "Phones" if i % 3 == 0 else "Chairs",
                "Sales": float(100 + (i * 5)),
                "Profit": float(20 + (i * 2)),
                "Quantity": int(1 + (i % 10)),
                "Discount": float((i % 5) * 0.05)
            })

        df = pd.DataFrame(data)
        # Ensure exactly 237 rows and 11 columns
        self.assertEqual(df.shape, (237, 11))

        csv_buf = io.BytesIO()
        df.to_csv(csv_buf, index=False)
        csv_bytes = csv_buf.getvalue()

        # Process into session
        meta = dataset_service.process_file_bytes(csv_bytes, "slicer_test_237.csv", self.session)
        self.assertEqual(meta.total_rows, 237)
        self.assertEqual(meta.total_columns, 11)

    def tearDown(self):
        session_manager.clear_session(self.session.session_id)

    def test_region_and_state_slicers_full_lifecycle(self):
        # Initial: create a KPI and a chart to monitor dashboard-wide reactive updates
        kpi_ok, _, kpi = dashboard_service.create_kpi(self.session, "Sales", "sum", "Total Sales")
        self.assertTrue(kpi_ok)
        chart_ok, _, chart = dashboard_service.create_chart(
            self.session, "bar", "Category", "Sales", agg="sum", title="Sales by Category"
        )
        self.assertTrue(chart_ok)

        initial_total_sales = kpi.value
        self.assertGreater(initial_total_sales, 0)
        initial_chart_id = chart.id

        # Case 1 & 2: Natural language command to add Region and State slicers
        cmd_res = dashboard_service.process_command(self.session, "Add the slicer of Region and State")
        self.assertTrue(cmd_res.success)
        self.assertEqual(cmd_res.intent, "ADD_SLICER")
        self.assertIn("Region", cmd_res.message)
        self.assertIn("State", cmd_res.message)

        # Confirm 2 slicers were created in dashboard state
        filter_cols = [f.column for f in self.session.filters]
        self.assertIn("Region", filter_cols)
        self.assertIn("State", filter_cols)

        region_slicer = next(f for f in self.session.filters if f.column == "Region")
        state_slicer = next(f for f in self.session.filters if f.column == "State")

        # Distinct non-null options dynamically extracted
        self.assertEqual(set(region_slicer.options), {"East", "North", "South", "West"})
        # When no region is selected, state slicer displays all available states (13 states)
        self.assertEqual(len(state_slicer.options), 13)
        self.assertIn("Maharashtra", state_slicer.options)
        self.assertIn("Karnataka", state_slicer.options)
        self.assertIn("Delhi", state_slicer.options)

        # Case 3: Select one region ('West')
        apply_ok, _ = dashboard_service.apply_filter(self.session, "Region", ["West"])
        self.assertTrue(apply_ok)

        # Case 4: Confirm State options update dependent on selected region
        state_slicer = next(f for f in self.session.filters if f.column == "State")
        # Western states only: Goa, Gujarat, Maharashtra, Rajasthan
        expected_west_states = {"Goa", "Gujarat", "Maharashtra", "Rajasthan"}
        self.assertEqual(set(state_slicer.options), expected_west_states)
        self.assertNotIn("Karnataka", state_slicer.options)
        self.assertNotIn("Delhi", state_slicer.options)
        self.assertNotIn("Bihar", state_slicer.options)

        # Verify active dataset filtered to West only
        filtered_df = self.session.get_filtered_df()
        self.assertTrue(all(filtered_df["Region"] == "West"))
        west_rows = len(filtered_df)
        self.assertGreater(west_rows, 0)
        self.assertLess(west_rows, 237)

        # Case 5: Select multiple regions ('West', 'South')
        apply_ok, _ = dashboard_service.apply_filter(self.session, "Region", ["West", "South"])
        self.assertTrue(apply_ok)

        state_slicer = next(f for f in self.session.filters if f.column == "State")
        expected_west_south_states = {
            "Goa", "Gujarat", "Maharashtra", "Rajasthan",  # West
            "Karnataka", "Tamil Nadu", "Kerala"           # South
        }
        self.assertEqual(set(state_slicer.options), expected_west_south_states)
        self.assertNotIn("Delhi", state_slicer.options)
        self.assertNotIn("Bihar", state_slicer.options)

        filtered_df = self.session.get_filtered_df()
        self.assertTrue(all(filtered_df["Region"].isin(["West", "South"])))
        self.assertEqual(len(filtered_df[filtered_df["Region"] == "North"]), 0)

        # Case 6 & 7: Select one state ('Maharashtra') while Region has ['West', 'South']
        apply_ok, _ = dashboard_service.apply_filter(self.session, "State", ["Maharashtra"])
        self.assertTrue(apply_ok)

        # Case 8: Confirm AND logic: Region in ['West', 'South'] AND State == 'Maharashtra'
        filtered_df = self.session.get_filtered_df()
        self.assertTrue(all(filtered_df["State"] == "Maharashtra"))
        self.assertTrue(all(filtered_df["Region"] == "West"))
        mh_rows = len(filtered_df)
        self.assertGreater(mh_rows, 0)
        self.assertLess(mh_rows, west_rows)

        # Confirm every chart and KPI updates reactively
        updated_kpi = next(k for k in self.session.kpis if k.metric_col == "Sales")
        expected_sales_sum = float(filtered_df["Sales"].sum())
        self.assertAlmostEqual(updated_kpi.value, expected_sales_sum, places=2)
        self.assertNotEqual(updated_kpi.value, initial_total_sales)

        # Remove individual selection: deselect State (or clear State filter)
        dashboard_service.clear_filter(self.session, "State")
        filtered_df = self.session.get_filtered_df()
        self.assertTrue(all(filtered_df["Region"].isin(["West", "South"])))
        self.assertEqual(len(filtered_df), len(self.session.df_working[self.session.df_working["Region"].isin(["West", "South"])]))

        # Case 9: Clear all filters and verify original dataset view returns
        dashboard_service.clear_filter(self.session)
        self.assertEqual(len(self.session.active_filters), 0)
        filtered_df = self.session.get_filtered_df()
        self.assertEqual(len(filtered_df), 237)

        # Verify state options expand back to all 13 states
        state_slicer = next(f for f in self.session.filters if f.column == "State")
        self.assertEqual(len(state_slicer.options), 13)

        # KPI returns to original total sales
        restored_kpi = next(k for k in self.session.kpis if k.metric_col == "Sales")
        self.assertAlmostEqual(restored_kpi.value, initial_total_sales, places=2)

        # Case 10: Verify existing charts and dashboard components remain intact
        self.assertEqual(len(self.session.charts), 1)
        self.assertEqual(self.session.charts[0].id, initial_chart_id)
        self.assertEqual(len(self.session.kpis), 1)

        # Verify original dataset was preserved without modification
        self.assertEqual(len(self.session.df_original), 237)
        self.assertEqual(self.session.df_original.shape, (237, 11))

        # Test remove slicer function
        dashboard_service.remove_slicer(self.session, "State")
        remaining_filter_cols = [f.column for f in self.session.filters]
        self.assertNotIn("State", remaining_filter_cols)
        self.assertIn("Region", remaining_filter_cols)

    def test_multilingual_slicer_commands(self):
        # 1. Hindi command
        res_hi = dashboard_service.process_command(self.session, "Region aur State ka slicer lagao")
        self.assertTrue(res_hi.success)
        self.assertEqual(res_hi.intent, "ADD_SLICER")
        self.assertIn("Region", [f.column for f in self.session.filters])
        self.assertIn("State", [f.column for f in self.session.filters])

        # Reset slicers
        self.session.filters = []

        # 2. Marathi command
        res_mr = dashboard_service.process_command(self.session, "Region aani State cha slicer tayar kara")
        self.assertTrue(res_mr.success)
        self.assertEqual(res_mr.intent, "ADD_SLICER")
        self.assertIn("Region", [f.column for f in self.session.filters])
        self.assertIn("State", [f.column for f in self.session.filters])

        # Reset slicers
        self.session.filters = []

        # 3. Hinglish code-mixed command
        res_cm = dashboard_service.process_command(self.session, "Region and State slicer banao")
        self.assertTrue(res_cm.success)
        self.assertEqual(res_cm.intent, "ADD_SLICER")
        self.assertIn("Region", [f.column for f in self.session.filters])
        self.assertIn("State", [f.column for f in self.session.filters])


class TestVoiceAssistantPipeline(unittest.TestCase):
    """
    Tests covering all 10 scenarios for the shared Text + Voice AI Dashboard Assistant pipeline.
    """

    def setUp(self):
        self.session = session_manager.create_session("Voice Assistant Test Session")
        data = [
            {"Order_ID": "ORD-1", "Order_Date": "2023-01-10", "Region": "West", "State": "Maharashtra", "Category": "Technology", "Product_Name": "Phone A", "Sales": 1000.0, "Profit": 200.0, "Quantity": 2},
            {"Order_ID": "ORD-2", "Order_Date": "2023-02-15", "Region": "West", "State": "Gujarat", "Category": "Furniture", "Product_Name": "Chair B", "Sales": 500.0, "Profit": 100.0, "Quantity": 1},
            {"Order_ID": "ORD-3", "Order_Date": "2023-03-20", "Region": "South", "State": "Karnataka", "Category": "Office Supplies", "Product_Name": "Paper C", "Sales": 300.0, "Profit": 80.0, "Quantity": 5},
            {"Order_ID": "ORD-4", "Order_Date": "2023-04-25", "Region": "North", "State": "Delhi", "Category": "Technology", "Product_Name": "Laptop D", "Sales": 2200.0, "Profit": 550.0, "Quantity": 3},
            {"Order_ID": "ORD-5", "Order_Date": "2023-05-12", "Region": "East", "State": "West Bengal", "Category": "Furniture", "Product_Name": "Desk E", "Sales": 1500.0, "Profit": 320.0, "Quantity": 2},
            {"Order_ID": "ORD-6", "Order_Date": "2023-06-18", "Region": "West", "State": "Maharashtra", "Category": "Technology", "Product_Name": "Tablet F", "Sales": 800.0, "Profit": 150.0, "Quantity": 1},
        ]
        csv_bytes = pd.DataFrame(data).to_csv(index=False).encode("utf-8")
        dataset_service.process_file_bytes(csv_bytes, "voice_test_data.csv", self.session)

    def tearDown(self):
        session_manager.clear_session(self.session.session_id)

    def test_01_02_03_04_cross_modal_text_and_voice_chart_lifecycle(self):
        # 1. Create chart via text
        res_text = dashboard_service.process_command(
            self.session, "Create a bar chart of sales by region", source="text"
        )
        self.assertTrue(res_text.success)
        self.assertEqual(res_text.source, "text")
        self.assertEqual(len(self.session.charts), 1)
        self.assertEqual(self.session.charts[0].chart_type, "bar")
        first_chart_id = self.session.charts[0].id

        # 4. Modify text-created chart using voice
        res_voice_mod = dashboard_service.process_command(
            self.session, "Change it to a pie chart", source="voice"
        )
        self.assertTrue(res_voice_mod.success)
        self.assertEqual(res_voice_mod.source, "voice")
        self.assertEqual(self.session.charts[0].id, first_chart_id)
        self.assertEqual(self.session.charts[0].chart_type, "pie")
        self.assertIsNotNone(res_voice_mod.tts_summary)

        # 2. Create second chart via voice
        res_voice_create = dashboard_service.process_command(
            self.session, "Show monthly sales in a line chart", source="voice"
        )
        self.assertTrue(res_voice_create.success)
        self.assertEqual(len(self.session.charts), 2)
        self.assertEqual(self.session.charts[1].chart_type, "line")
        second_chart_id = self.session.charts[1].id
        self.assertEqual(self.session.command_history[-1]["source"], "voice")

        # 3. Modify voice-created chart using text
        res_text_mod = dashboard_service.process_command(
            self.session, "Change it to a bar chart", source="text"
        )
        self.assertTrue(res_text_mod.success)
        self.assertEqual(self.session.charts[1].id, second_chart_id)
        self.assertEqual(self.session.charts[1].chart_type, "bar")

        # Ordinal reference: "Change the first chart to a donut chart"
        res_first = dashboard_service.process_command(
            self.session, "Change the first chart to a donut chart", source="voice"
        )
        self.assertTrue(res_first.success)
        self.assertEqual(self.session.charts[0].chart_type, "donut")
        self.assertEqual(self.session.charts[1].chart_type, "bar")

    def test_05_06_voice_kpi_and_multiple_slicers(self):
        # 5. Create KPI through voice
        res_kpi = dashboard_service.process_command(
            self.session, "Create a KPI for total revenue", source="voice"
        )
        self.assertTrue(res_kpi.success)
        self.assertEqual(res_kpi.intent, "CREATE_KPI")
        self.assertEqual(len(self.session.kpis), 1)
        self.assertAlmostEqual(self.session.kpis[0].value, 6300.0, places=2)
        self.assertIn("KPI", res_kpi.tts_summary or "")

        # 6. Add multiple slicers through voice
        res_slicers = dashboard_service.process_command(
            self.session, "Add Region and State slicers", source="voice"
        )
        self.assertTrue(res_slicers.success)
        self.assertEqual(res_slicers.intent, "ADD_SLICER")
        filter_cols = [f.column for f in self.session.filters]
        self.assertIn("Region", filter_cols)
        self.assertIn("State", filter_cols)

    def test_07_08_multilingual_filters_and_code_mixed_voice(self):
        # Create KPI first to verify dashboard-wide filter recalculation
        dashboard_service.process_command(self.session, "Create a KPI for total revenue", source="voice")
        self.assertAlmostEqual(self.session.kpis[0].value, 6300.0, places=2)

        # 7a. English value filter: "Filter the dashboard to show only Maharashtra."
        res_mh = dashboard_service.process_command(
            self.session, "Filter the dashboard to show only Maharashtra.", source="voice"
        )
        self.assertTrue(res_mh.success)
        self.assertEqual(res_mh.intent, "APPLY_FILTER")
        # Maharashtra sales = 1000 + 800 = 1800
        self.assertAlmostEqual(self.session.kpis[0].value, 1800.0, places=2)

        # Clear filters via voice
        res_clear = dashboard_service.process_command(self.session, "Clear all filters", source="voice")
        self.assertTrue(res_clear.success)
        self.assertAlmostEqual(self.session.kpis[0].value, 6300.0, places=2)

        # 7b. Hinglish filter: "Sirf West dikhao"
        res_hi_flt = dashboard_service.process_command(self.session, "Sirf West dikhao", source="voice")
        self.assertTrue(res_hi_flt.success)
        self.assertEqual(res_hi_flt.intent, "APPLY_FILTER")
        # West sales = 1000 + 500 + 800 = 2300
        self.assertAlmostEqual(self.session.kpis[0].value, 2300.0, places=2)

        # Clear again & test Marathi value filter: "फक्त Delhi दाखवा"
        dashboard_service.process_command(self.session, "Filter kadha", source="voice")
        res_mr_flt = dashboard_service.process_command(self.session, "फक्त Delhi दाखवा", source="voice")
        self.assertTrue(res_mr_flt.success)
        self.assertAlmostEqual(self.session.kpis[0].value, 2200.0, places=2)

        # 8. Code-mixed chart commands
        res_hinglish = dashboard_service.process_command(
            self.session, "Top five products by profit dikhao", source="voice"
        )
        self.assertTrue(res_hinglish.success)
        self.assertEqual(self.session.charts[-1].top_n, 5)
        self.assertEqual(self.session.charts[-1].y_col, "Profit")

        res_marathi_mix = dashboard_service.process_command(
            self.session, "Monthly sales cha line chart tayar kara", source="voice"
        )
        self.assertTrue(res_marathi_mix.success)
        self.assertEqual(self.session.charts[-1].chart_type, "line")
        self.assertEqual(self.session.charts[-1].time_group, "month")

    def test_09_10_unclear_incomplete_and_speech_failures(self):
        # 9a. Empty / filler unclear speech
        res_empty = dashboard_service.process_command(self.session, "   um   ", source="voice")
        self.assertFalse(res_empty.success)
        self.assertEqual(res_empty.intent, "UNCLEAR")
        self.assertEqual(len(self.session.charts), 0)

        # 9b. Unrecognized gibberish doesn't create fake charts
        res_garbled = dashboard_service.process_command(self.session, "random background noise xyz", source="voice")
        self.assertFalse(res_garbled.success)
        self.assertEqual(res_garbled.intent, "UNRECOGNIZED")
        self.assertEqual(len(self.session.charts), 0)

        # 9c. Incomplete KPI command asks clarification instead of failing silently
        res_incomplete_kpi = dashboard_service.process_command(self.session, "Create a KPI", source="voice")
        self.assertTrue(res_incomplete_kpi.requires_clarification)
        self.assertIsNotNone(res_incomplete_kpi.clarification)
        self.assertEqual(res_incomplete_kpi.clarification.parameter_needed, "metric_col")
        self.assertIsNotNone(res_incomplete_kpi.updated_state.pending_clarification)

        # Resolve clarification via voice/text
        res_resolved = dashboard_service.process_command(self.session, "Sales", source="voice")
        self.assertTrue(res_resolved.success)
        self.assertFalse(res_resolved.requires_clarification)
        self.assertEqual(len(self.session.kpis), 1)
        self.assertIsNone(res_resolved.updated_state.pending_clarification)

        # 9d. Incomplete chart command asks clarification
        res_incomplete_chart = dashboard_service.process_command(self.session, "Create a bar chart", source="voice")
        self.assertTrue(res_incomplete_chart.requires_clarification)
        self.assertEqual(res_incomplete_chart.clarification.parameter_needed, "metric_col")
        dashboard_service.process_command(self.session, "Profit", source="voice")
        self.assertEqual(len(self.session.charts), 1)

        # 9e. Ambiguous MODIFY_CHART clarification with 2 charts exercises language_service path cleanly
        dashboard_service.process_command(self.session, "Create a bar chart of sales by region", source="text")
        self.session.selected_chart_id = None
        res_mod_ambig = dashboard_service.process_command(self.session, "Change the chart to a pie chart", source="voice")
        self.assertTrue(res_mod_ambig.requires_clarification)
        chosen_option = res_mod_ambig.clarification.options[0]
        res_mod_done = dashboard_service.process_command(self.session, chosen_option, source="voice")
        self.assertTrue(res_mod_done.success)
        self.assertEqual(self.session.charts[0].chart_type, "pie")

        # 10. Audio transcription failure (empty/too-short silence bytes)
        ok, txt, details = speech_service.transcribe_audio_bytes(b"", "empty.wav")
        self.assertFalse(ok)
        self.assertEqual(txt, "")
        self.assertEqual(details.get("error"), "empty_audio")

        ok2, txt2, details2 = speech_service.transcribe_audio_bytes(b"RIFF0000", "short.wav")
        self.assertFalse(ok2)
        self.assertEqual(details2.get("error"), "empty_audio")

    def test_11_asgi_voice_and_text_endpoints_end_to_end(self):
        async def run_api_checks():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                # 1. Speech status endpoint
                status_res = await client.get("/api/speech/status")
                self.assertEqual(status_res.status_code, 200)
                status_json = status_res.json()
                self.assertIn("engine", status_json)
                self.assertIn("supported_languages", status_json)

                # 2. Voice-to-command unified execution endpoint (mocking Whisper audio decoding with real speech pipeline)
                fake_audio = b"RIFF" + (b"\x00" * 512)
                with patch.object(
                    speech_service,
                    "transcribe_audio_bytes",
                    return_value=(True, "Create a bar chart of sales by region", {"language": "en", "engine": "faster-whisper"}),
                ):
                    voice_res = await client.post(
                        "/api/command/voice",
                        data={"session_id": self.session.session_id, "language": "en-IN", "auto_execute": "true"},
                        files={"file": ("voice.wav", fake_audio, "audio/wav")},
                    )
                    self.assertEqual(voice_res.status_code, 200)
                    vjson = voice_res.json()
                    self.assertTrue(vjson["success"])
                    self.assertEqual(vjson["transcribed_text"], "Create a bar chart of sales by region")
                    cmd_resp = vjson["command_response"]
                    self.assertTrue(cmd_resp["success"])
                    self.assertEqual(cmd_resp["source"], "voice")
                    self.assertEqual(len(cmd_resp["updated_state"]["charts"]), 1)
                    self.assertEqual(cmd_resp["updated_state"]["charts"][0]["chart_type"], "bar")

                # 3. Modify voice-created chart via text /api/command/process endpoint
                text_res = await client.post(
                    "/api/command/process",
                    json={"session_id": self.session.session_id, "command": "Change it to a pie chart", "source": "text"},
                )
                self.assertEqual(text_res.status_code, 200)
                tjson = text_res.json()
                self.assertTrue(tjson["success"])
                self.assertEqual(tjson["source"], "text")
                self.assertEqual(tjson["updated_state"]["charts"][0]["chart_type"], "pie")

                # 4. Failed transcription (silence / error) returns clean non-crashing response
                with patch.object(
                    speech_service,
                    "transcribe_audio_bytes",
                    return_value=(False, "", {"error": "no_speech", "message": "No clear speech was detected."}),
                ):
                    fail_res = await client.post(
                        "/api/command/voice",
                        data={"session_id": self.session.session_id, "auto_execute": "true"},
                        files={"file": ("silence.wav", fake_audio, "audio/wav")},
                    )
                    self.assertEqual(fail_res.status_code, 200)
                    fjson = fail_res.json()
                    self.assertFalse(fjson["success"])
                    self.assertIsNone(fjson["command_response"])
                    self.assertEqual(len(self.session.charts), 1)  # State preserved

        asyncio.run(run_api_checks())

    def test_12_devanagari_voice_transcripts_context_override_and_tts(self):
        # 1. Devanagari Hindi & Marathi voice transcripts (as emitted by Web Speech hi-IN / mr-IN or Whisper)
        res_hi_chart = dashboard_service.process_command(
            self.session, "मंथली सेल्स का बार चार्ट बनाओ", source="voice"
        )
        self.assertTrue(res_hi_chart.success)
        self.assertEqual(res_hi_chart.detected_language, "Hindi")
        self.assertEqual(self.session.charts[0].y_col, "Sales")
        self.assertEqual(self.session.charts[0].time_group, "month")
        self.assertTrue(any("\u0900" <= ch <= "\u097f" for ch in (res_hi_chart.tts_summary or "")))

        # 2. Second chart via English voice
        res_en_chart = dashboard_service.process_command(
            self.session, "Create a line chart of profit by region", source="voice"
        )
        self.assertTrue(res_en_chart.success)
        self.assertEqual(len(self.session.charts), 2)
        first_id = self.session.charts[0].id

        # 3. UI selected_chart_id context_override targets the first chart even though second was created last
        res_ctx = dashboard_service.process_command(
            self.session,
            "Change it to a pie chart",
            source="voice",
            context_override={"selected_chart_id": first_id},
        )
        self.assertTrue(res_ctx.success)
        self.assertEqual(self.session.charts[0].chart_type, "pie")
        self.assertEqual(self.session.charts[1].chart_type, "line")

        # 4. Devanagari Marathi filter value alias ("फक्त महाराष्ट्र दाखवा" -> State == Maharashtra)
        dashboard_service.process_command(self.session, "Create a KPI for total revenue", source="voice")
        res_mr_flt = dashboard_service.process_command(
            self.session, "फक्त महाराष्ट्र दाखवा", source="voice"
        )
        self.assertTrue(res_mr_flt.success)
        self.assertEqual(res_mr_flt.detected_language, "Marathi")
        self.assertAlmostEqual(self.session.kpis[0].value, 1800.0, places=2)
        self.assertTrue(any("\u0900" <= ch <= "\u097f" for ch in (res_mr_flt.tts_summary or "")))

        # 5. Devanagari Top-N spoken transcript ("टॉप 5 प्रोडक्ट्स बाय प्रॉफिट दिखाओ")
        dashboard_service.process_command(self.session, "Clear all filters", source="voice")
        res_top_dev = dashboard_service.process_command(
            self.session, "टॉप 5 प्रोडक्ट्स बाय प्रॉफिट दिखाओ", source="voice"
        )
        self.assertTrue(res_top_dev.success)
        self.assertEqual(self.session.charts[-1].top_n, 5)
        self.assertEqual(self.session.charts[-1].y_col, "Profit")

        # 6. Top-3 ambiguity check
        res_top3 = dashboard_service.process_command(self.session, "Show top 3", source="voice")
        self.assertTrue(res_top3.requires_clarification)
        self.assertIn("Top 3", res_top3.clarification.question)
        self.assertEqual(res_top3.clarification.partial_entities.get("top_n"), 3)

    def test_13_all_prompt_voice_commands_histogram_delete_explore_and_wav_silence(self):
        import io as _io
        import wave as _wave

        # 1. Exact 5 multilingual commands from specification
        cmds = [
            ("Create a bar chart of sales by region.", "bar", "Region", "Sales"),
            ("Region ke according sales ka chart banao.", "bar", "Region", "Sales"),
            ("Region nusar sales cha chart tayar kara.", "bar", "Region", "Sales"),
            ("Top five products by profit dikhao.", "horizontal_bar", "Product_Name", "Profit"),
            ("Sales cha monthly line chart banva.", "line", "Order_Date", "Sales"),
        ]
        for text, exp_type, exp_x, exp_y in cmds:
            res = dashboard_service.process_command(self.session, text, source="voice")
            self.assertTrue(res.success, msg=f"Failed on command: {text} -> {res.message}")
            chart = self.session.charts[-1]
            self.assertEqual(chart.chart_type, exp_type)
            self.assertEqual(chart.x_col, exp_x)
            self.assertEqual(chart.y_col, exp_y)

        # 2. Histogram creation
        res_hist = dashboard_service.process_command(
            self.session, "Create a histogram of sales.", source="voice"
        )
        self.assertTrue(res_hist.success)
        self.assertEqual(self.session.charts[-1].chart_type, "histogram")
        self.assertEqual(self.session.charts[-1].title, "Distribution of Sales")

        # 3. Explore dataset columns (numeric & categorical)
        res_exp_num = dashboard_service.process_command(
            self.session, "Explore Sales column", source="voice"
        )
        self.assertTrue(res_exp_num.success)
        self.assertEqual(res_exp_num.intent, "EXPLORE_COLUMN")
        self.assertIn("Sum=", res_exp_num.message)
        self.assertIn("stats", res_exp_num.entities)

        res_exp_cat = dashboard_service.process_command(
            self.session, "Explore Region", source="voice"
        )
        self.assertTrue(res_exp_cat.success)
        self.assertEqual(res_exp_cat.intent, "EXPLORE_COLUMN")
        self.assertIn("Top values:", res_exp_cat.message)

        # 4. Delete chart (ambiguous clarification -> DELETE_CHART resolution)
        count_before = len(self.session.charts)
        self.session.selected_chart_id = None
        res_del_ambig = dashboard_service.process_command(
            self.session, "Delete chart", source="voice"
        )
        self.assertTrue(res_del_ambig.requires_clarification)
        self.assertEqual(res_del_ambig.clarification.original_intent, "DELETE_CHART")
        chosen = res_del_ambig.clarification.options[0]
        res_del_done = dashboard_service.process_command(self.session, chosen, source="voice")
        self.assertTrue(res_del_done.success)
        self.assertEqual(len(self.session.charts), count_before - 1)

        # 5. Real 16 kHz PCM WAV silence buffer triggers deterministic no_speech failure
        wav_buf = _io.BytesIO()
        with _wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 8000)  # 0.5s pure silence
        ok, txt, details = speech_service.transcribe_audio_bytes(
            wav_buf.getvalue(), "silence.wav"
        )
        self.assertFalse(ok)
        self.assertEqual(txt, "")
        self.assertEqual(details.get("error"), "no_speech")

    def test_14_chart_modify_order_id_repro_and_all_12_scenarios(self):
        # Load full superstore_sales.csv (500 rows, Order_ID is first column!)
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        with open(os.path.join(repo_root, "sample_datasets", "superstore_sales.csv"), "rb") as f:
            superstore_bytes = f.read()
        real_session = session_manager.create_session("Real Superstore Modify Test")
        try:
            dataset_service.process_file_bytes(superstore_bytes, "superstore_sales.csv", real_session)

            # 0a. Smart categorical default avoids Order_ID when no grouping column specified
            cats_ranked = validation_service.get_categorical_columns(real_session.dataset_meta.columns)
            self.assertNotEqual(cats_ranked[0].name, "Order_ID")

            # 0b. Reproduce exact user bug: create Sales by Order_ID, then complain it's not looking good
            r_oid = dashboard_service.process_command(
                real_session, "Create a bar chart of sales by Order_ID", source="voice"
            )
            self.assertTrue(r_oid.success)
            oid_chart_id = real_session.charts[0].id
            self.assertEqual(real_session.charts[0].x_col, "Order_ID")

            r_complain = dashboard_service.process_command(
                real_session, "Sum of sales by Order_ID is not looking good. Can you change it?", source="voice"
            )
            self.assertNotEqual(r_complain.intent, "UNRECOGNIZED")
            self.assertTrue(r_complain.requires_clarification)
            self.assertIn("Order_ID", r_complain.clarification.question)
            self.assertTrue(any("Region" in opt or "Category" in opt for opt in r_complain.clarification.options))

            # User replies "Use Region" -> modifies same chart in place!
            r_fix = dashboard_service.process_command(real_session, "Use Region", source="voice")
            self.assertTrue(r_fix.success)
            self.assertEqual(len(real_session.charts), 1)
            self.assertEqual(real_session.charts[0].id, oid_chart_id)
            self.assertEqual(real_session.charts[0].x_col, "Region")
            self.assertEqual(real_session.charts[0].y_col, "Sales")

            # Keep a KPI and slicer to verify unrelated components stay intact
            dashboard_service.process_command(real_session, "Create a KPI for total revenue", source="text")
            dashboard_service.process_command(real_session, "Add Region and State slicers", source="voice")
            self.assertEqual(len(real_session.kpis), 1)
            self.assertEqual(len(real_session.filters), 2)

            # 1 & 2. Voice-created chart modified via voice ("Change it to a line chart.")
            r_line = dashboard_service.process_command(real_session, "Change it to a line chart.", source="voice")
            self.assertTrue(r_line.success)
            self.assertEqual(real_session.charts[0].id, oid_chart_id)
            self.assertEqual(real_session.charts[0].chart_type, "line")

            # 3 & 4. Text-created chart modified via voice ("Make this a horizontal bar chart.")
            r_txt = dashboard_service.process_command(
                real_session, "Create a bar chart of profit by category.", source="text"
            )
            self.assertTrue(r_txt.success)
            self.assertEqual(len(real_session.charts), 2)
            second_id = real_session.charts[1].id

            r_hbar = dashboard_service.process_command(
                real_session, "Make this a horizontal bar chart.", source="voice"
            )
            self.assertTrue(r_hbar.success)
            self.assertEqual(len(real_session.charts), 2)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertEqual(real_session.charts[1].chart_type, "horizontal_bar")

            # 5. Change grouping column via text & voice ("Modify the chart to show sales by category." / "Replace Category with Sub_Category.")
            r_grp1 = dashboard_service.process_command(
                real_session, "Modify the chart to show sales by category.", source="text"
            )
            self.assertTrue(r_grp1.success)
            self.assertEqual(len(real_session.charts), 2)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertEqual(real_session.charts[1].x_col, "Category")
            self.assertEqual(real_session.charts[1].y_col, "Sales")

            r_grp2 = dashboard_service.process_command(
                real_session, "Replace Category with Sub_Category.", source="voice"
            )
            self.assertTrue(r_grp2.success)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertEqual(real_session.charts[1].x_col, "Sub_Category")

            # 6. Change chart type on first chart explicitly ("Change the existing sales chart..." or ordinal)
            r_pie = dashboard_service.process_command(
                real_session, "Change the first chart to a pie chart.", source="text"
            )
            self.assertTrue(r_pie.success)
            self.assertEqual(real_session.charts[0].id, oid_chart_id)
            self.assertEqual(real_session.charts[0].chart_type, "pie")

            # 7. Update chart title (on second chart)
            real_session.selected_chart_id = second_id
            r_title = dashboard_service.process_command(
                real_session, "Change the title to Regional Sales Performance.", source="voice"
            )
            self.assertTrue(r_title.success)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertEqual(real_session.charts[1].title, "Regional Sales Performance")

            # 8. Change aggregation from SUM to COUNT
            r_agg = dashboard_service.process_command(
                real_session, "Change aggregation from sum to count.", source="voice"
            )
            self.assertTrue(r_agg.success)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertEqual(real_session.charts[1].agg, "count")

            # 9. Apply sorting and top-N
            r_sort = dashboard_service.process_command(
                real_session, "Now sort it in descending order.", source="voice"
            )
            self.assertTrue(r_sort.success)
            self.assertEqual(real_session.charts[1].sort_order, "desc")

            r_top = dashboard_service.process_command(
                real_session, "Show only the top five.", source="voice"
            )
            self.assertTrue(r_top.success)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertEqual(real_session.charts[1].top_n, 5)
            self.assertEqual(len(real_session.charts[1].plotly_spec["data"][0]["y"]), 5)

            # 10. Fix overlapping category labels & increase width
            r_back_bar = dashboard_service.process_command(real_session, "Make it a bar chart.", source="text")
            self.assertTrue(r_back_bar.success)
            r_overlap = dashboard_service.process_command(
                real_session, "The category labels are overlapping. Fix them.", source="voice"
            )
            self.assertTrue(r_overlap.success)
            self.assertEqual(real_session.charts[1].id, second_id)
            self.assertTrue(real_session.charts[1].layout_options.get("rotate_labels"))
            self.assertEqual(real_session.charts[1].plotly_spec["layout"]["xaxis"].get("tickangle"), -40)

            r_width = dashboard_service.process_command(
                real_session, "Increase the chart width.", source="text"
            )
            self.assertTrue(r_width.success)
            self.assertEqual(real_session.charts[1].width, "full")

            # 11. Modify chart after applying a dashboard filter
            r_flt = dashboard_service.process_command(
                real_session, "Filter the dashboard to show only West", source="text"
            )
            self.assertTrue(r_flt.success)
            west_only_vals = list(real_session.charts[1].plotly_spec["data"][0]["y"])
            r_mod_flt = dashboard_service.process_command(
                real_session, "Change aggregation from count to sum.", source="voice"
            )
            self.assertTrue(r_mod_flt.success)
            self.assertEqual(real_session.charts[1].id, second_id)
            sum_west_vals = list(real_session.charts[1].plotly_spec["data"][0]["y"])
            self.assertNotEqual(west_only_vals, sum_west_vals)

            # 12. Unclear modification asks clarification ("Make it better.")
            r_unclear = dashboard_service.process_command(real_session, "Make it better.", source="voice")
            self.assertTrue(r_unclear.requires_clarification)
            self.assertEqual(r_unclear.clarification.original_intent, "CHART_MODIFY")

            # Unrelated chart, KPI, and slicers remained intact
            self.assertEqual(len(real_session.charts), 2)
            self.assertEqual(len(real_session.kpis), 1)
            self.assertEqual(len(real_session.filters), 2)
        finally:
            session_manager.clear_session(real_session.session_id)

    def test_15_multilingual_normalization_and_hindi_marathi_pipeline(self):
        """
        Tests Whisper config, ASR normalization repairs, all 10 Hindi/Marathi/code-mixed
        test commands, categorical count vs unrelated SUM guard, and uncertain speech fallback.
        """
        from app.core.config import settings
        from app.services.speech_service import SpeechService, speech_service
        from app.services.normalization_service import normalization_service

        # 1. ASR config must use multilingual 'small' and never force 'auto' to English
        self.assertEqual(settings.WHISPER_MODEL_SIZE, "small")
        self.assertIsNone(SpeechService.LANG_HINT_MAP["auto"])
        self.assertEqual(SpeechService.LANG_HINT_MAP["hi"], "hi")
        self.assertEqual(SpeechService.LANG_HINT_MAP["mr"], "mr")
        status = speech_service.get_status()
        self.assertIn("small", status["model_size"])

        csv_path = os.path.abspath(
            os.path.join(
                os.path.dirname(__file__),
                "..", "..", "..", "frontend", "public", "sample_datasets", "superstore_sales.csv"
            )
        )
        with open(csv_path, "rb") as f:
            csv_bytes = f.read()

        def run_isolated(cmd: str, source: str = "voice"):
            s = session_manager.create_session()
            try:
                dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s)
                res = dashboard_service.process_command(s, cmd, source=source)
                return res, list(s.charts), list(s.kpis), list(s.filters)
            finally:
                session_manager.clear_session(s.session_id)

        # 2. Reproduce actual reported ASR garbles and verify NormalizationService recovery
        cols = ["Order_ID", "Order_Date", "Region", "State", "Category", "Sub_Category", "Product_Name", "Sales", "Quantity", "Discount", "Profit"]
        norm1 = normalization_service.normalize("Agent SE Piecha Bano.", available_columns=cols)
        self.assertIn("pie chart banao", norm1["normalized_text"].lower())

        res_garble1, charts_g1, _, _ = run_isolated("Agent SE Piecha Bano.")
        self.assertTrue(res_garble1.success)
        self.assertEqual(res_garble1.intent, "AMBIGUOUS")
        self.assertIsNotNone(res_garble1.clarification)
        self.assertEqual(res_garble1.clarification.parameter_needed, "group_by")
        self.assertEqual(len(charts_g1), 0)  # Never executes a random chart on incomplete command

        res_garble2, charts_g2, _, _ = run_isolated("Regen cha picha banao.")
        self.assertTrue(res_garble2.success)
        self.assertEqual(res_garble2.intent, "CREATE_CHART")
        self.assertEqual(len(charts_g2), 1)
        self.assertEqual(charts_g2[0].chart_type, "pie")
        self.assertEqual(charts_g2[0].x_col, "Region")
        self.assertIsNone(charts_g2[0].y_col)
        self.assertEqual(charts_g2[0].agg, "count")

        # 3. Verify all 10 commands from Requirement 8 (plus follow-up clarification on chart-only requests)
        ambiguous_pie_cmds = [
            ("Ek pie chart banao.", "Region"),
            ("एक पाई चार्ट बनाओ।", "Category"),
            ("एक पाय चार्ट तयार करा.", "State"),
        ]
        for cmd, follow_up_col in ambiguous_pie_cmds:
            s = session_manager.create_session()
            try:
                dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s)
                res = dashboard_service.process_command(s, cmd, source="voice")
                self.assertTrue(res.success, f"Failed on: {cmd}")
                self.assertEqual(res.intent, "AMBIGUOUS", f"Expected clarification on: {cmd}")
                self.assertIsNotNone(res.clarification)
                self.assertEqual(res.clarification.parameter_needed, "group_by")
                self.assertIn("I heard 'pie chart'", res.clarification.question)

                res2 = dashboard_service.process_command(s, follow_up_col, source="voice")
                self.assertTrue(res2.success)
                self.assertEqual(res2.intent, "CREATE_CHART")
                self.assertEqual(len(s.charts), 1)
                self.assertEqual(s.charts[0].chart_type, "pie")
                self.assertEqual(s.charts[0].x_col, follow_up_col)
                self.assertIsNone(s.charts[0].y_col)
                self.assertEqual(s.charts[0].agg, "count")
            finally:
                session_manager.clear_session(s.session_id)

        # Categorical pie without unrelated SUM(Sales)
        res4, charts4, _, _ = run_isolated("Region cha pie chart banao.")
        self.assertTrue(res4.success)
        self.assertEqual(res4.intent, "CREATE_CHART")
        self.assertEqual((charts4[0].chart_type, charts4[0].x_col, charts4[0].y_col, charts4[0].agg), ("pie", "Region", None, "count"))

        # Metric + grouping commands (Roman Marathi, Devanagari Hindi, Devanagari Marathi)
        for cmd, expected_x in [
            ("Region nusar sales dakhva.", "Region"),
            ("बिक्री के अनुसार चार्ट बनाओ।", "Category"),
            ("विक्रीनुसार चार्ट दाखवा.", "Category"),
            ("क्षेत्र के अनुसार बिक्री दिखाओ।", "Region"),
            ("प्रदेशानुसार विक्री दाखवा.", "Region"),
            ("Region wise sales dakhva.", "Region"),
        ]:
            r, chs, _, _ = run_isolated(cmd)
            self.assertTrue(r.success, f"Failed on: {cmd} -> {r.message}")
            self.assertEqual(r.intent, "CREATE_CHART", f"Wrong intent for: {cmd}")
            self.assertEqual(chs[0].chart_type, "bar", f"Wrong chart_type for: {cmd}")
            self.assertEqual(chs[0].x_col, expected_x, f"Wrong x_col for: {cmd}")
            self.assertEqual(chs[0].y_col, "Sales", f"Wrong y_col for: {cmd}")

        # Top 5 products (code-mixed) — asks which metric to rank Top 5 by, then creates Top 5 Product_Name chart
        s_top = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s_top)
            r_top = dashboard_service.process_command(s_top, "Top five products cha bar chart kara.", source="voice")
            self.assertTrue(r_top.success)
            self.assertEqual(r_top.intent, "AMBIGUOUS")
            self.assertIsNotNone(r_top.clarification)
            self.assertEqual(r_top.clarification.parameter_needed, "metric_col")

            r_top2 = dashboard_service.process_command(s_top, "Sales", source="voice")
            self.assertTrue(r_top2.success)
            self.assertEqual(r_top2.intent, "SHOW_TOP_N")
            self.assertEqual(s_top.charts[0].x_col, "Product_Name")
            self.assertEqual(s_top.charts[0].y_col, "Sales")
            self.assertEqual(s_top.charts[0].top_n, 5)
        finally:
            session_manager.clear_session(s_top.session_id)

        # KPI commands (Roman Marathi & Devanagari Marathi)
        for cmd in ["Total sales cha KPI banao.", "एकूण विक्रीचा KPI तयार करा."]:
            r_kpi, _, kpis, _ = run_isolated(cmd)
            self.assertTrue(r_kpi.success, f"KPI failed for: {cmd}")
            self.assertEqual(r_kpi.intent, "CREATE_KPI")
            self.assertEqual(len(kpis), 1)
            self.assertEqual(kpis[0].metric_col, "Sales")
            self.assertEqual(kpis[0].agg, "sum")

        # Filter commands (Devanagari Marathi & Roman Marathi)
        for cmd in ["महाराष्ट्राचा फिल्टर लावा.", "Maharashtra cha filter lava."]:
            r_flt, _, _, flts = run_isolated(cmd)
            self.assertTrue(r_flt.success, f"Filter failed for: {cmd}")
            self.assertEqual(r_flt.intent, "APPLY_FILTER")
            self.assertEqual(len(flts), 1)
            self.assertEqual(flts[0].column, "State")
            self.assertEqual(flts[0].current_value, ["Maharashtra"])

        # 4. Uncertain / unrecognizable voice speech must NOT execute any random action
        r_unk, ch_unk, kpi_unk, flt_unk = run_isolated("xyz blabla random", source="voice")
        self.assertFalse(r_unk.success)
        self.assertEqual(r_unk.intent, "UNRECOGNIZED")
        self.assertIn("xyz blabla random", r_unk.message)
        self.assertEqual(len(ch_unk), 0)
        self.assertEqual(len(kpi_unk), 0)
        self.assertEqual(len(flt_unk), 0)

    def test_16_voice_timing_stages_uncertain_guard_and_clarification_escape(self):
        """
        Verifies stage timing instrumentation, uncertain transcription guard on /api/command/voice,
        WAV silence trimming, clarification escape when user speaks a new command, and consecutive
        voice command execution without chart duplication.
        """
        import asyncio
        import httpx
        import numpy as np
        from app.main import app
        from app.services.speech_service import SpeechService, speech_service

        # 1. _trim_silence_16k trims leading/trailing silence while keeping speech window
        sr = 16000
        lead_silence = np.zeros(sr, dtype=np.float32)  # 1s silence
        speech_burst = (0.25 * np.sin(2 * np.pi * 440 * np.linspace(0, 0.5, sr // 2, dtype=np.float32))).astype(np.float32)
        tail_silence = np.zeros(sr, dtype=np.float32)  # 1s silence
        combined = np.concatenate([lead_silence, speech_burst, tail_silence])
        trimmed = SpeechService._trim_silence_16k(combined)
        self.assertLess(len(trimmed), len(combined) * 0.6)
        self.assertGreaterEqual(len(trimmed), len(speech_burst))

        # 2. Clarification escape + rapid consecutive commands
        csv_path = os.path.abspath(
            os.path.join(
                os.path.dirname(__file__),
                "..", "..", "..", "frontend", "public", "sample_datasets", "superstore_sales.csv"
            )
        )
        with open(csv_path, "rb") as f:
            csv_bytes = f.read()

        s = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s)

            # Speak incomplete "Create a pie chart." -> sets pending_clarification
            r1 = dashboard_service.process_command(s, "Create a pie chart.", source="voice")
            self.assertTrue(r1.requires_clarification)
            self.assertIsNotNone(r1.timings_ms)
            self.assertIn("intent_ms", r1.timings_ms)
            self.assertIn("context_ms", r1.timings_ms)
            self.assertIn("execution_ms", r1.timings_ms)
            self.assertIn("total_pipeline_ms", r1.timings_ms)

            # Immediately speak a brand-new full command instead of answering the stale clarification
            r2 = dashboard_service.process_command(s, "Region cha chart banao.", source="voice")
            self.assertTrue(r2.success, f"Expected new command to escape stale clarification: {r2.message}")
            self.assertEqual(r2.intent, "CREATE_CHART")
            self.assertEqual(len(s.charts), 1)
            self.assertEqual(s.charts[0].x_col, "Region")
            self.assertIsNone(s.pending_clarification)

            # Consecutive KPI + Filter + Modify in place (must NOT duplicate chart)
            r3 = dashboard_service.process_command(s, "Create a KPI for total sales.", source="voice")
            self.assertTrue(r3.success)
            self.assertEqual(len(s.kpis), 1)

            r4 = dashboard_service.process_command(s, "Add a Region filter.", source="voice")
            self.assertTrue(r4.success)
            self.assertEqual(len(s.filters), 1)

            r5 = dashboard_service.process_command(s, "Change this chart to a pie chart.", source="voice")
            self.assertTrue(r5.success)
            self.assertEqual(r5.intent, "CHART_MODIFY")
            self.assertEqual(len(s.charts), 1)
            self.assertEqual(s.charts[0].chart_type, "pie")

            r6 = dashboard_service.process_command(s, "Change this chart to a bar chart.", source="voice")
            self.assertTrue(r6.success)
            self.assertEqual(len(s.charts), 1)
            self.assertEqual(s.charts[0].chart_type, "bar")
        finally:
            session_manager.clear_session(s.session_id)

        # 3. Uncertain transcript on /api/command/voice must NOT auto-execute
        async def check_voice_uncertain():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                sess = session_manager.create_session()
                dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", sess)
                try:
                    from app.services.gemini_transcription import gemini_transcription_service
                    with patch.object(
                        gemini_transcription_service,
                        "is_configured",
                        return_value=False,
                    ), patch.object(
                        speech_service,
                        "transcribe_audio_bytes",
                        return_value=(
                            True,
                            "some garbled text",
                            {
                                "engine": "faster-whisper",
                                "model_size": "small",
                                "language": "en",
                                "probability": 0.15,
                                "is_uncertain": True,
                                "timings_ms": {"decode_ms": 1.0, "model_load_ms": 0.0, "infer_ms": 200.0, "total_asr_ms": 201.0},
                            },
                        ),
                    ):
                        resp = await client.post(
                            "/api/command/voice",
                            data={"session_id": sess.session_id, "auto_execute": "true"},
                            files={"file": ("uncertain.wav", b"RIFF0000WAVEfmt ", "audio/wav")},
                        )
                        self.assertEqual(resp.status_code, 200)
                        body = resp.json()
                        self.assertTrue(body["success"])
                        self.assertTrue(body["uncertain"])
                        self.assertIsNone(body["command_response"])
                        self.assertIn("timings_ms", body)
                        self.assertEqual(len(sess.charts), 0)
                finally:
                    session_manager.clear_session(sess.session_id)

        asyncio.run(check_voice_uncertain())

    def test_17_marathi_english_mixed_asr_and_all_10_commands(self):
        """
        Tests real user Marathi-English ASR transcripts (Test 1 & Test 2),
        partial chart-type clarification, contextual follow-ups ('Ata pie chart kar',
        'Chart la line chart madhe badal'), and all 10 Marathi-English test commands.
        """
        from app.services.normalization_service import normalization_service

        csv_path = os.path.abspath(
            os.path.join(
                os.path.dirname(__file__),
                "..", "..", "..", "frontend", "public", "sample_datasets", "superstore_sales.csv"
            )
        )
        with open(csv_path, "rb") as f:
            csv_bytes = f.read()

        def run_isolated(cmd: str):
            s = session_manager.create_session()
            try:
                dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s)
                res = dashboard_service.process_command(s, cmd, source="voice")
                return res, list(s.charts), list(s.kpis), list(s.filters)
            finally:
                session_manager.clear_session(s.session_id)

        # Real mic Test 1 & Test 2 reproductions (original raw_text is also preserved!)
        r_t1, ch_t1, _, _ = run_isolated("मेक्र पाय चार्ट प्रीजन.")
        self.assertTrue(r_t1.success)
        self.assertEqual(r_t1.intent, "CREATE_CHART")
        self.assertEqual(ch_t1[0].chart_type, "pie")
        self.assertEqual(ch_t1[0].x_col, "Region")
        self.assertEqual(ch_t1[0].agg, "count")

        r_t2, ch_t2, _, _ = run_isolated("रीजन चाट साएडिए, रीजन चाट बाई चाट बनु.")
        self.assertTrue(r_t2.success, f"Test 2 failed: {r_t2.message}")
        self.assertEqual(r_t2.intent, "CREATE_CHART")
        self.assertEqual(ch_t2[0].chart_type, "pie")
        self.assertEqual(ch_t2[0].x_col, "Region")
        self.assertEqual(ch_t2[0].agg, "count")

        # Partial unclear chart utterance with Region identified -> asks chart_type instead of generic error
        s_clar = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s_clar)
            r_partial = dashboard_service.process_command(s_clar, "रीजन चाट साएडिए", source="voice")
            self.assertTrue(r_partial.requires_clarification)
            self.assertEqual(r_partial.clarification.parameter_needed, "chart_type")
            r_resolved = dashboard_service.process_command(s_clar, "Pie", source="voice")
            self.assertTrue(r_resolved.success)
            self.assertEqual(s_clar.charts[0].chart_type, "pie")
            self.assertEqual(s_clar.charts[0].x_col, "Region")
        finally:
            session_manager.clear_session(s_clar.session_id)

        # Normalization preserves raw_text and tracks context-aware fixes
        norm_t2 = normalization_service.normalize("रीजन चाट साएडिए, रीजन चाट बाई चाट बनु.")
        self.assertEqual(norm_t2["raw_text"], "रीजन चाट साएडिए, रीजन चाट बाई चाट बनु.")
        self.assertIn("pie chart", norm_t2["normalized_text"])

        # All 10 Marathi-English / Devanagari commands (including contextual sequential modifications)
        # 1. Ek pie chart banav. -> asks group_by
        r1, _, _, _ = run_isolated("Ek pie chart banav.")
        self.assertTrue(r1.requires_clarification)
        self.assertEqual(r1.clarification.parameter_needed, "group_by")
        self.assertEqual(r1.detected_language, "Marathi-English")

        # 2. Region cha pie chart banav.
        r2, ch2, _, _ = run_isolated("Region cha pie chart banav.")
        self.assertTrue(r2.success)
        self.assertEqual((ch2[0].chart_type, ch2[0].x_col, ch2[0].y_col, ch2[0].agg), ("pie", "Region", None, "count"))

        # 3. Region nusar sales dakhav.
        r3, ch3, _, _ = run_isolated("Region nusar sales dakhav.")
        self.assertTrue(r3.success)
        self.assertEqual((ch3[0].chart_type, ch3[0].x_col, ch3[0].y_col, ch3[0].agg), ("bar", "Region", "Sales", "sum"))

        # Sequential conversation for #4 -> #5 -> #8 (no duplicate charts!)
        s_seq = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_bytes, "superstore_sales.csv", s_seq)
            # 4. Sales cha bar chart banav.
            r4 = dashboard_service.process_command(s_seq, "Sales cha bar chart banav.", source="voice")
            self.assertTrue(r4.success)
            self.assertEqual(len(s_seq.charts), 1)
            self.assertEqual(s_seq.charts[0].chart_type, "bar")
            self.assertEqual(s_seq.charts[0].y_col, "Sales")

            # 5. Ata pie chart kar. -> modifies chart in place (still 1 chart!)
            r5 = dashboard_service.process_command(s_seq, "Ata pie chart kar.", source="voice")
            self.assertTrue(r5.success)
            self.assertEqual(r5.intent, "CHART_MODIFY")
            self.assertEqual(len(s_seq.charts), 1)
            self.assertEqual(s_seq.charts[0].chart_type, "pie")

            # 8. Chart la line chart madhe badal. -> modifies chart in place (still 1 chart!)
            r8 = dashboard_service.process_command(s_seq, "Chart la line chart madhe badal.", source="voice")
            self.assertTrue(r8.success)
            self.assertEqual(r8.intent, "CHART_MODIFY")
            self.assertEqual(len(s_seq.charts), 1)
            self.assertEqual(s_seq.charts[0].chart_type, "line")

            # 6. Total sales cha KPI banav.
            r6 = dashboard_service.process_command(s_seq, "Total sales cha KPI banav.", source="voice")
            self.assertTrue(r6.success)
            self.assertEqual(r6.intent, "CREATE_KPI")
            self.assertEqual(len(s_seq.kpis), 1)

            # 7. Region cha filter lav.
            r7 = dashboard_service.process_command(s_seq, "Region cha filter lav.", source="voice")
            self.assertTrue(r7.success)
            self.assertEqual(r7.intent, "ADD_SLICER")
            self.assertEqual(len(s_seq.filters), 1)
            self.assertEqual(s_seq.filters[0].column, "Region")
        finally:
            session_manager.clear_session(s_seq.session_id)

        # 9. रीजन नुसार पाय चार्ट बनवा.
        r9, ch9, _, _ = run_isolated("रीजन नुसार पाय चार्ट बनवा.")
        self.assertTrue(r9.success)
        self.assertEqual(r9.detected_language, "Marathi")
        self.assertEqual((ch9[0].chart_type, ch9[0].x_col, ch9[0].y_col, ch9[0].agg), ("pie", "Region", None, "count"))

        # 10. एकूण विक्रीचा KPI तयार करा.
        r10, _, kpi10, _ = run_isolated("एकूण विक्रीचा KPI तयार करा.")
        self.assertTrue(r10.success)
        self.assertEqual(r10.detected_language, "Marathi")
        self.assertEqual(kpi10[0].metric_col, "Sales")
        self.assertEqual(kpi10[0].agg, "sum")

    def test_18_user_real_dataset_tests_abc_and_10_commands(self):
        """
        Tests the user's exact 14-column schema (where 'Sales' does NOT exist, while
        'Item', 'Actual Price', 'List Price', 'Discount %', 'Salesperson', 'Sales Grade' exist),
        reproducing Tests A, B, and C plus all 10 Section 10 commands.
        """
        csv_content = (
            "JE Code,Store,Country,Region,Date,Item,Salesperson,List Price,Actual Price,Discount %,Price Category,Discount Category,Price Category2,Sales Grade\n"
            "JE01,StoreA,India,West,2024-01-10,Laptop,Amit,1200,1100,8.3,High,Low,Premium,A\n"
            "JE02,StoreB,India,South,2024-01-15,Phone,Neha,800,720,10.0,Mid,Med,Standard,B\n"
            "JE03,StoreA,India,West,2024-02-10,Tablet,Rahul,600,540,10.0,Mid,Med,Standard,B\n"
            "JE04,StoreC,India,North,2024-02-20,Laptop,Priya,1250,1150,8.0,High,Low,Premium,A\n"
        ).encode("utf-8")

        def new_schema_session():
            s = session_manager.create_session()
            dataset_service.process_file_bytes(csv_content, "retail_prices.csv", s)
            return s

        # Test A: English spoken "item versus sales" -> finds Item, notices Sales missing, asks Actual Price / Count
        s_a = new_schema_session()
        try:
            for phrasing in [
                "So generate one part chart for item versus sales grid and displayed.",
                "So generate one bar chart for item versus sales graph and display.",
            ]:
                s_sub = new_schema_session()
                try:
                    ra = dashboard_service.process_command(s_sub, phrasing, source="voice")
                    self.assertTrue(ra.success)
                    self.assertTrue(ra.requires_clarification, f"Expected missing_metric clarification for: {phrasing}")
                    self.assertEqual(ra.clarification.parameter_needed, "missing_metric_choice")
                    self.assertIn("Item", ra.clarification.question)
                    self.assertIn("no Sales column", ra.clarification.question)
                    self.assertEqual(len(s_sub.charts), 0)

                    # Choosing Actual Price creates Item vs Actual Price bar chart
                    ra2 = dashboard_service.process_command(s_sub, "Actual Price", source="voice")
                    self.assertTrue(ra2.success)
                    self.assertEqual(s_sub.charts[0].chart_type, "bar")
                    self.assertEqual(s_sub.charts[0].x_col, "Item")
                    self.assertEqual(s_sub.charts[0].y_col, "Actual Price")
                finally:
                    session_manager.clear_session(s_sub.session_id)

            # Test B followed immediately by Test C in the same session!
            rb = dashboard_service.process_command(
                s_a,
                "मलाई बार चार्ट वाईजे जो दिस्पलेगरनार अएटम्स अनी शेल्स ग्रिट्चा कंपरेद.",
                source="voice",
            )
            self.assertTrue(rb.success)
            self.assertEqual(rb.detected_language, "Marathi")
            self.assertTrue(rb.requires_clarification)
            self.assertEqual(rb.clarification.parameter_needed, "missing_metric_choice")
            self.assertIn("Item", rb.clarification.question)

            # Test C while Test B's clarification is pending -> MUST NOT pass full sentence as column name!
            rc = dashboard_service.process_command(
                s_a,
                "मुला एक बार चार्ट बनुम पायजे, जो दिस्पले करनार, अइटम्स अनी शिल्से दिखाओ.",
                source="voice",
            )
            self.assertTrue(rc.success, f"Test C must not fail as missing column: {rc.message}")
            self.assertNotIn("does not exist", rc.message)
            self.assertTrue(rc.requires_clarification)
            self.assertEqual(rc.clarification.parameter_needed, "missing_metric_choice")
            self.assertIn("Item", rc.clarification.question)

            # Answering "Count of Item" creates Distribution of Item cleanly
            rc_count = dashboard_service.process_command(s_a, "Count of Item", source="voice")
            self.assertTrue(rc_count.success)
            self.assertEqual(s_a.charts[0].x_col, "Item")
            self.assertIsNone(s_a.charts[0].y_col)
            self.assertEqual(s_a.charts[0].agg, "count")
        finally:
            session_manager.clear_session(s_a.session_id)

        # All 10 Section 10 commands on exact 14-column schema
        s_ten = new_schema_session()
        try:
            # 1. Create a bar chart for Item. -> distribution of Item (no missing metric requested)
            r1 = dashboard_service.process_command(s_ten, "Create a bar chart for Item.", source="voice")
            self.assertTrue(r1.success)
            self.assertEqual((s_ten.charts[0].chart_type, s_ten.charts[0].x_col, s_ten.charts[0].agg), ("bar", "Item", "count"))

            # 2. Create a bar chart comparing Item and Actual Price. -> no unnecessary clarification!
            r2 = dashboard_service.process_command(s_ten, "Create a bar chart comparing Item and Actual Price.", source="voice")
            self.assertTrue(r2.success)
            self.assertFalse(r2.requires_clarification)
            self.assertEqual((s_ten.charts[1].chart_type, s_ten.charts[1].x_col, s_ten.charts[1].y_col), ("bar", "Item", "Actual Price"))

            # 3. Item versus Sales graph display. -> asks Actual Price vs Count of Item
            r3 = dashboard_service.process_command(s_ten, "Item versus Sales graph display.", source="voice")
            self.assertTrue(r3.requires_clarification)
            self.assertEqual(r3.clarification.parameter_needed, "missing_metric_choice")

            # 4. Item ani Sales cha bar chart banav. -> escapes #3 & asks Actual Price vs Count of Item
            r4 = dashboard_service.process_command(s_ten, "Item ani Sales cha bar chart banav.", source="voice")
            self.assertTrue(r4.requires_clarification)
            self.assertEqual(r4.clarification.parameter_needed, "missing_metric_choice")

            # 5. Item नुसार Actual Price दाखवा. -> escapes #4 & plots Item vs Actual Price
            r5 = dashboard_service.process_command(s_ten, "Item नुसार Actual Price दाखवा.", source="voice")
            self.assertTrue(r5.success)
            self.assertEqual((s_ten.charts[-1].x_col, s_ten.charts[-1].y_col), ("Item", "Actual Price"))

            # 6. Items aur Actual Price ka bar chart banao.
            r6 = dashboard_service.process_command(s_ten, "Items aur Actual Price ka bar chart banao.", source="voice")
            self.assertTrue(r6.success)
            self.assertEqual((s_ten.charts[-1].chart_type, s_ten.charts[-1].x_col, s_ten.charts[-1].y_col), ("bar", "Item", "Actual Price"))

            # 7. एक बार चार्ट तयार करा. -> asks group_by clarification
            r7 = dashboard_service.process_command(s_ten, "एक बार चार्ट तयार करा.", source="voice")
            self.assertTrue(r7.requires_clarification)
            self.assertEqual(r7.clarification.parameter_needed, "group_by")

            # 8. Item आणि Actual Price चा बार चार्ट बनवा. -> escapes #7 & creates Item vs Actual Price bar chart
            r8 = dashboard_service.process_command(s_ten, "Item आणि Actual Price चा बार चार्ट बनवा.", source="voice")
            self.assertTrue(r8.success)
            self.assertEqual((s_ten.charts[-1].chart_type, s_ten.charts[-1].x_col, s_ten.charts[-1].y_col), ("bar", "Item", "Actual Price"))

            # 9. Item नुसार चार्ट दाखवा.
            r9 = dashboard_service.process_command(s_ten, "Item नुसार चार्ट दाखवा.", source="voice")
            self.assertTrue(r9.success)
            self.assertEqual((s_ten.charts[-1].chart_type, s_ten.charts[-1].x_col, s_ten.charts[-1].agg), ("bar", "Item", "count"))
            charts_before_mod = len(s_ten.charts)

            # 10. Change this chart to a pie chart. -> modifies chart in place (no duplicate!)
            r10 = dashboard_service.process_command(s_ten, "Change this chart to a pie chart.", source="voice")
            self.assertTrue(r10.success)
            self.assertEqual(r10.intent, "CHART_MODIFY")
            self.assertEqual(len(s_ten.charts), charts_before_mod)
            self.assertEqual(s_ten.charts[-1].chart_type, "pie")
        finally:
            session_manager.clear_session(s_ten.session_id)

    def test_19_chart_specific_targeting_multilingual_and_ambiguity(self):
        """
        Tests modifying, renaming, sorting, aggregating, grouping, rotating labels,
        selecting, and deleting specific charts by exact/normalized/fuzzy title across
        English, Hindi, Hinglish, and Marathi, plus ambiguous & nonexistent chart guards.
        """
        csv_content = (
            "Region,Store,Item,Discount Category,Sales,Actual Price\n"
            "North,StoreA,Laptop,Low,500,450\n"
            "South,StoreB,Phone,Med,800,720\n"
            "East,StoreC,Tablet,High,300,270\n"
            "West,StoreD,Monitor,Low,900,820\n"
            "Central,StoreE,Printer,Med,400,360\n"
            "Northeast,StoreF,Keyboard,High,200,180\n"
        ).encode("utf-8")

        s = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_content, "multi_chart.csv", s)
            # Add unrelated KPI & slicer to confirm they stay preserved
            dashboard_service.create_kpi(s, "Sales", "sum")
            dashboard_service.process_command(s, "Add a Region filter.", source="text")

            # Create 4 named charts matching specification examples
            ok1, _, c1 = dashboard_service.create_chart(s, "bar", "Item", None, agg="count", title="Distribution of Item")
            ok2, _, c2 = dashboard_service.create_chart(s, "line", "Region", "Sales", agg="sum", title="Sales by Region")
            ok3, _, c3 = dashboard_service.create_chart(s, "bar", "Store", "Actual Price", agg="sum", title="Actual Price by Store")
            ok4, _, c4 = dashboard_service.create_chart(s, "pie", "Discount Category", None, agg="count", title="Discount Category Distribution")
            self.assertTrue(all([ok1, ok2, ok3, ok4]))
            self.assertEqual(len(s.charts), 4)
            id1, id2, id3, id4 = c1.id, c2.id, c3.id, c4.id

            # 1. Modify 1st chart by exact name (text) without changing data or other charts
            r1 = dashboard_service.process_command(s, "Change Distribution of Item to a pie chart.", source="text")
            self.assertTrue(r1.success, r1.message)
            self.assertEqual(r1.intent, "CHART_MODIFY")
            self.assertEqual(len(s.charts), 4)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].chart_type, "pie")
            self.assertEqual(s.charts[0].x_col, "Item")
            self.assertEqual(s.charts[0].agg, "count")
            self.assertEqual(s.charts[1].chart_type, "line")  # untouched

            # 2. Modify 2nd chart by exact name (Convert -> bar, Top 5, Make horizontal)
            r2 = dashboard_service.process_command(s, "Convert Sales by Region into a bar chart.", source="voice")
            self.assertTrue(r2.success, r2.message)
            self.assertEqual(s.charts[1].id, id2)
            self.assertEqual(s.charts[1].chart_type, "bar")

            r2_top = dashboard_service.process_command(s, "Change Sales by Region to show the top 5 regions.", source="text")
            self.assertTrue(r2_top.success, r2_top.message)
            self.assertEqual(s.charts[1].top_n, 5)

            r2_horiz = dashboard_service.process_command(s, "Make Sales by Region horizontal.", source="voice")
            self.assertTrue(r2_horiz.success, r2_horiz.message)
            self.assertEqual(s.charts[1].chart_type, "horizontal_bar")
            self.assertEqual(s.charts[0].chart_type, "pie")  # c1 untouched

            # 3. Modify 3rd chart by name (line, asc sort, average agg, rotate labels)
            self.assertTrue(dashboard_service.process_command(s, "Make Actual Price by Store a line chart.", source="voice").success)
            self.assertEqual(s.charts[2].chart_type, "line")
            self.assertTrue(dashboard_service.process_command(s, "Sort Actual Price by Store in ascending order.", source="text").success)
            self.assertEqual(s.charts[2].sort_order, "asc")
            self.assertEqual(s.charts[1].sort_order, "desc")  # c2 sort unaffected!
            self.assertTrue(dashboard_service.process_command(s, "Change Actual Price by Store to use average instead of sum.", source="text").success)
            self.assertEqual(s.charts[2].agg, "avg")
            self.assertTrue(dashboard_service.process_command(s, "Rotate the labels of Actual Price by Store.", source="voice").success)
            self.assertTrue(s.charts[2].layout_options.get("rotate_labels"))
            self.assertEqual(s.charts[2].id, id3)

            # 4. Rename 1st chart and then target it using its NEW name (same chart_id!)
            r_ren = dashboard_service.process_command(s, "Rename Distribution of Item to Item Analysis.", source="text")
            self.assertTrue(r_ren.success, r_ren.message)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].title, "Item Analysis")

            # Multilingual targeting of new title "Item Analysis"
            self.assertTrue(dashboard_service.process_command(s, "Item Analysis ko bar chart mein badlo.", source="voice").success)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].chart_type, "bar")

            self.assertTrue(dashboard_service.process_command(s, "Item Analysis ला pie chart मध्ये बदला.", source="voice").success)
            self.assertEqual(s.charts[0].chart_type, "pie")

            self.assertTrue(dashboard_service.process_command(s, "Item Analysis cha chart line chart kar.", source="voice").success)
            self.assertEqual(s.charts[0].chart_type, "line")

            # Marathi rename using "चे नाव ... ठेवा" + Hindi sort / Devanagari
            r_mr_ren = dashboard_service.process_command(s, "Item Analysis चे नाव Product Summary ठेवा.", source="voice")
            self.assertTrue(r_mr_ren.success, r_mr_ren.message)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].title, "Product Summary")

            r_fix = dashboard_service.process_command(s, "Fix overlapping labels in Product Summary.", source="text")
            self.assertTrue(r_fix.success, r_fix.message)
            self.assertEqual(s.charts[0].id, id1)

            r_grp = dashboard_service.process_command(s, "Group Product Summary by Store.", source="text")
            self.assertTrue(r_grp.success, r_grp.message)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].x_col, "Store")

            # 5. Marathi sort on Sales by Region without altering other charts
            r_mr_sort = dashboard_service.process_command(s, "Sales by Region ला descending order मध्ये sort करा.", source="voice")
            self.assertTrue(r_mr_sort.success, r_mr_sort.message)
            self.assertEqual(s.charts[1].sort_order, "desc")
            self.assertEqual(s.charts[2].sort_order, "asc")  # c3 still asc

            # 6. Consecutive follow-up workflow after selecting chart by name
            self.assertTrue(dashboard_service.process_command(s, "Select Sales by Region and change it to a bar chart.", source="text").success)
            self.assertEqual(s.charts[1].id, id2)
            self.assertEqual(s.charts[1].chart_type, "bar")
            self.assertEqual(s.selected_chart_id, id2)

            self.assertTrue(dashboard_service.process_command(s, "Now sort it descending.", source="voice").success)
            self.assertTrue(dashboard_service.process_command(s, "Show only the top five.", source="text").success)
            r_ren2 = dashboard_service.process_command(s, "Rename it Regional Sales Analysis.", source="voice")
            self.assertTrue(r_ren2.success, r_ren2.message)
            self.assertEqual(s.charts[1].id, id2)
            self.assertEqual(s.charts[1].title, "Regional Sales Analysis")

            # Switch target via explicit title even when Regional Sales Analysis is selected
            r_title_c3 = dashboard_service.process_command(
                s, "Change the title of Actual Price by Store to Store Pricing Analysis.", source="text"
            )
            self.assertTrue(r_title_c3.success, r_title_c3.message)
            self.assertEqual(s.charts[2].id, id3)
            self.assertEqual(s.charts[2].title, "Store Pricing Analysis")

            # 7. Delete specific chart by name without deleting others
            r_del4 = dashboard_service.process_command(s, "Remove Discount Category Distribution.", source="text")
            self.assertTrue(r_del4.success, r_del4.message)
            self.assertEqual(len(s.charts), 3)
            self.assertFalse(any(c.id == id4 for c in s.charts))

            r_del3 = dashboard_service.process_command(s, "Delete the chart named Store Pricing Analysis.", source="voice")
            self.assertTrue(r_del3.success, r_del3.message)
            self.assertEqual(len(s.charts), 2)
            self.assertFalse(any(c.id == id3 for c in s.charts))

            # KPI and Region slicer stayed intact!
            self.assertEqual(len(s.kpis), 1)
            self.assertEqual(len(s.filters), 1)

            # 8. Nonexistent named chart must fail cleanly without creating or mutating any chart
            r_missing = dashboard_service.process_command(s, "Change Quarterly Profit Trend to a pie chart.", source="text")
            self.assertFalse(r_missing.success)
            self.assertEqual(len(s.charts), 2)

            r_missing_del = dashboard_service.process_command(s, "Delete Nonexistent Summary.", source="voice")
            self.assertFalse(r_missing_del.success)
            self.assertEqual(len(s.charts), 2)

            # 9. Ambiguous similar chart names trigger clarification & never guess
            dashboard_service.create_chart(s, "bar", "Store", "Sales", agg="sum", title="Sales by Store")
            dashboard_service.create_chart(s, "line", "Region", "Sales", agg="sum", title="Sales by Region")
            r_amb = dashboard_service.process_command(s, "Change Sales to pie chart.", source="text")
            self.assertTrue(r_amb.requires_clarification, f"Expected ambiguity clarification for tied Sales charts: {r_amb.message}")
            self.assertEqual(r_amb.clarification.parameter_needed, "target_chart")
            self.assertTrue(any("Sales by Store" in opt for opt in r_amb.clarification.options))
            self.assertTrue(any("Sales by Region" in opt for opt in r_amb.clarification.options))

            # Resolving ambiguity modifies ONLY the chosen chart!
            r_amb_res = dashboard_service.process_command(s, "Sales by Region", source="text")
            self.assertTrue(r_amb_res.success, r_amb_res.message)
            chosen_reg = next(c for c in s.charts if c.title == "Sales by Region")
            untouched_store = next(c for c in s.charts if c.title == "Sales by Store")
            self.assertEqual(chosen_reg.chart_type, "pie")
            self.assertEqual(untouched_store.chart_type, "bar")
        finally:
            session_manager.clear_session(s.session_id)

    def test_20_natural_language_chart_renaming_all_patterns(self):
        """
        Tests natural-language chart renaming across English, Hindi, Hinglish, Roman Marathi,
        and Devanagari Marathi (including 'ch nav change kar, <New> sobt'), preserving exact
        new title casing, chart_id, chart_type, axes, aggregation, and active filters.
        """
        csv_content = (
            "Category,Region,Sales,Profit\n"
            "Technology,West,500,120\n"
            "Furniture,East,300,60\n"
            "Office Supplies,North,200,40\n"
        ).encode("utf-8")

        patterns = [
            ("Change the name of Sum of Sales by Category to Sales Vs Category.", "text"),
            ("Sum of Sales by Category ka naam Sales Vs Category rakho.", "voice"),
            ("Sum of Sales by Category ch nav Sales Vs Category thev.", "voice"),
            ("Sum of Sales by Category ch nav change kar, Sales Vs Category sobt.", "voice"),
            ("Sum of Sales by Category चे नाव Sales Vs Category ठेवा.", "voice"),
            ("Sum of Sales by Category का नाम Sales Vs Category रखो.", "voice"),
            ("Sum of Sales by Category च नाव चेंज कर, Sales Vs Category सोबत.", "voice"),
        ]

        for cmd, src in patterns:
            s = session_manager.create_session()
            try:
                dataset_service.process_file_bytes(csv_content, "rename_test.csv", s)
                ok_c, _, c_target = dashboard_service.create_chart(
                    s, "bar", "Category", "Sales", agg="sum", title="Sum of Sales by Category"
                )
                ok_o, _, c_other = dashboard_service.create_chart(
                    s, "line", "Region", "Profit", agg="avg", title="Average Profit by Region"
                )
                self.assertTrue(ok_c and ok_o)
                orig_id = c_target.id
                other_id = c_other.id
                dashboard_service.apply_filter(s, "Region", "West")

                res = dashboard_service.process_command(s, cmd, source=src)
                self.assertTrue(res.success, f"Rename failed for [{cmd}]: {res.message}")
                self.assertEqual(res.intent, "CHART_MODIFY")
                self.assertEqual(res.entities.get("operation"), "UPDATE_CHART_TITLE")
                self.assertEqual(res.entities.get("target", {}).get("chart_title"), "Sum of Sales by Category")
                self.assertEqual(res.entities.get("parameters", {}).get("new_title"), "Sales Vs Category")

                # Verify chart count, ID preservation, axes/agg/type preservation, and exact displayed title
                self.assertEqual(len(s.charts), 2)
                renamed = next(c for c in s.charts if c.id == orig_id)
                untouched = next(c for c in s.charts if c.id == other_id)
                self.assertEqual(renamed.title, "Sales Vs Category")
                self.assertEqual(renamed.chart_type, "bar")
                self.assertEqual(renamed.x_col, "Category")
                self.assertEqual(renamed.y_col, "Sales")
                self.assertEqual(renamed.agg, "sum")
                self.assertEqual(renamed.plotly_spec["layout"]["title"]["text"], "Sales Vs Category")
                self.assertEqual(untouched.title, "Average Profit by Region")
                self.assertEqual(s.active_filters, {"Region": "West"})
            finally:
                session_manager.clear_session(s.session_id)

        # Verify general non-hardcoded chart name works identically
        s_gen = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_content, "rename_test.csv", s_gen)
            _, _, c_prof = dashboard_service.create_chart(
                s_gen, "pie", "Region", "Profit", agg="sum", title="Profit by Region"
            )
            r_gen = dashboard_service.process_command(
                s_gen, "Profit by Region ch nav change kar, Regional Profit Overview sobt.", source="voice"
            )
            self.assertTrue(r_gen.success, r_gen.message)
            self.assertEqual(s_gen.charts[0].id, c_prof.id)
            self.assertEqual(s_gen.charts[0].title, "Regional Profit Overview")
            self.assertEqual(s_gen.charts[0].chart_type, "pie")
        finally:
            session_manager.clear_session(s_gen.session_id)

    def test_21_complete_name_based_chart_manipulation_system(self):
        """
        End-to-end test covering all Operations A through I by chart name across
        English, Hindi, Hinglish, and Roman Marathi, chart registry metadata,
        chart-specific filters vs dashboard slicers, invalid parameter guards, and deletion.
        """
        from app.services.context_service import context_service

        csv_content = (
            "Region,State,Store,Category,Sales,Profit\n"
            "West,Maharashtra,StoreA,Technology,500,120\n"
            "West,Gujarat,StoreB,Furniture,300,60\n"
            "East,West Bengal,StoreC,Technology,200,50\n"
            "North,Delhi,StoreD,Office Supplies,700,190\n"
            "South,Karnataka,StoreE,Furniture,450,110\n"
            "Central,Madhya Pradesh,StoreF,Office Supplies,150,30\n"
        ).encode("utf-8")

        s = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_content, "complete_ops.csv", s)
            # Dashboard-wide KPI & slicer (must stay untouched throughout chart operations!)
            dashboard_service.create_kpi(s, "Sales", "sum")
            dashboard_service.process_command(s, "Add a Region filter.", source="text")

            # Create 2 distinct charts
            _, _, c_cat = dashboard_service.create_chart(
                s, "bar", "Category", "Sales", agg="sum", title="Sum of Sales by Category"
            )
            _, _, c_reg = dashboard_service.create_chart(
                s, "line", "Region", "Sales", agg="sum", title="Sales by Region"
            )
            id_cat, id_reg = c_cat.id, c_reg.id

            # Registry check
            reg = context_service.get_chart_registry(s)
            self.assertEqual(len(reg), 2)
            self.assertEqual(reg[0]["chart_id"], id_cat)
            self.assertEqual(reg[0]["grouping_column"], "Category")
            self.assertEqual(reg[0]["metric_column"], "Sales")

            # A & B: Chart type ("la pie chart kar")
            r_b = dashboard_service.process_command(s, "Sum of Sales by Category la pie chart kar.", source="voice")
            self.assertTrue(r_b.success, r_b.message)
            self.assertEqual(s.charts[0].id, id_cat)
            self.assertEqual(s.charts[0].chart_type, "pie")
            self.assertEqual(s.charts[1].chart_type, "line")  # untouched

            # C: X-axis / grouping replacement ("madhye Category chya aivaji Region ghe")
            r_c = dashboard_service.process_command(
                s, "Sum of Sales by Category madhye Category chya aivaji Region ghe.", source="voice"
            )
            self.assertTrue(r_c.success, r_c.message)
            self.assertEqual(s.charts[0].id, id_cat)
            self.assertEqual(s.charts[0].x_col, "Region")
            self.assertEqual(s.charts[0].y_col, "Sales")

            # Target Sales by Region with Marathi Store replacement ("Region chya aivaji Store ghe")
            r_c2 = dashboard_service.process_command(
                s, "Sales by Region madhye Region chya aivaji Store ghe.", source="text"
            )
            self.assertTrue(r_c2.success, r_c2.message)
            self.assertEqual(s.charts[1].id, id_reg)
            self.assertEqual(s.charts[1].x_col, "Store")

            # Reset chart 0 back to Category & Sales with clean title for remaining Marathi tests
            dashboard_service.update_chart(s, id_cat, new_type="bar", new_x_col="Category", new_y_col="Sales", new_agg="sum", new_title="Sum of Sales by Category")

            # D: Y-axis / metric replacement ("madhye Sales chya aivaji Profit ghe")
            r_d = dashboard_service.process_command(
                s, "Sum of Sales by Category madhye Sales chya aivaji Profit ghe.", source="voice"
            )
            self.assertTrue(r_d.success, r_d.message)
            self.assertEqual(s.charts[0].id, id_cat)
            self.assertEqual(s.charts[0].y_col, "Profit")

            # E: Aggregation (average & median) — target current chart title ("Sum of Profit by Category")
            cur_t0 = s.charts[0].title
            r_e1 = dashboard_service.process_command(s, f"{cur_t0} cha average kar.", source="voice")
            self.assertTrue(r_e1.success, r_e1.message)
            self.assertEqual(s.charts[0].agg, "avg")
            new_t0 = s.charts[0].title
            r_e2 = dashboard_service.process_command(s, f"{new_t0} cha median kar.", source="text")
            self.assertTrue(r_e2.success, r_e2.message)
            self.assertEqual(s.charts[0].agg, "median")

            # Restore title for subsequent clean targeting
            dashboard_service.update_chart(s, id_cat, new_title="Sum of Sales by Category")

            # F: Sorting, Top-N & Bottom-N
            r_f1 = dashboard_service.process_command(
                s, "Sum of Sales by Category la descending order madhe sort kar.", source="voice"
            )
            self.assertTrue(r_f1.success, r_f1.message)
            self.assertEqual(s.charts[0].sort_order, "desc")

            r_f2 = dashboard_service.process_command(
                s, "Sum of Sales by Category madhun top 2 categories dakhav.", source="voice"
            )
            self.assertTrue(r_f2.success, r_f2.message)
            self.assertEqual(s.charts[0].top_n, 2)
            self.assertEqual(s.charts[0].sort_order, "desc")

            dashboard_service.update_chart(s, id_cat, new_title="Sum of Sales by Category")
            r_f3 = dashboard_service.process_command(
                s, "Sum of Sales by Category madhun bottom 2 dakhav.", source="text"
            )
            self.assertTrue(r_f3.success, r_f3.message)
            self.assertEqual(s.charts[0].top_n, 2)
            self.assertEqual(s.charts[0].sort_order, "asc")

            # G: Chart-specific filters ("madhun fakt Maharashtra dakhav" -> does NOT touch dashboard active_filters!)
            dashboard_service.update_chart(s, id_cat, new_title="Sum of Sales by Category")
            r_g1 = dashboard_service.process_command(
                s, "Sum of Sales by Category madhun fakt Maharashtra dakhav.", source="voice"
            )
            self.assertTrue(r_g1.success, r_g1.message)
            self.assertEqual(s.charts[0].filter_conditions, [{"column": "State", "values": ["Maharashtra"]}])
            self.assertEqual(s.active_filters, {})  # Dashboard-wide filters untouched!
            self.assertEqual(s.charts[1].filter_conditions, [])  # Chart 2 untouched!

            # Invalid filter value leaves original chart untouched
            r_g_bad = dashboard_service.process_command(
                s, "Sum of Sales by Category madhun fakt Mars dakhav.", source="text"
            )
            self.assertFalse(r_g_bad.success)
            self.assertEqual(s.charts[0].filter_conditions, [{"column": "State", "values": ["Maharashtra"]}])

            # Remove chart-specific filter
            r_g2 = dashboard_service.process_command(s, "Remove filter from Sum of Sales by Category.", source="text")
            self.assertTrue(r_g2.success, r_g2.message)
            self.assertEqual(s.charts[0].filter_conditions, [])

            # H: Orientation, labels, resize, legend, alignment & color
            r_h1 = dashboard_service.process_command(s, "Sum of Sales by Category horizontal kar.", source="voice")
            self.assertTrue(r_h1.success, r_h1.message)
            self.assertEqual(s.charts[0].chart_type, "horizontal_bar")
            self.assertEqual(s.charts[0].orientation, "horizontal")

            r_h2 = dashboard_service.process_command(s, "Sum of Sales by Category che labels rotate kar.", source="voice")
            self.assertTrue(r_h2.success, r_h2.message)
            self.assertTrue(s.charts[0].layout_options.get("rotate_labels"))

            r_h3 = dashboard_service.process_command(s, "Sum of Sales by Category motha kar.", source="voice")
            self.assertTrue(r_h3.success, r_h3.message)
            self.assertEqual(s.charts[0].width, "full")
            self.assertEqual(s.charts[0].height, 440)

            r_h4 = dashboard_service.process_command(s, "Show data labels and hide legend on Sum of Sales by Category.", source="text")
            self.assertTrue(r_h4.success, r_h4.message)
            self.assertTrue(s.charts[0].layout_options.get("show_data_labels"))
            self.assertFalse(s.charts[0].layout_options.get("show_legend"))
            self.assertEqual(s.charts[0].plotly_spec["layout"]["showlegend"], False)

            # Invalid column replacement guard leaves chart unchanged
            prev_x = s.charts[0].x_col
            r_bad_col = dashboard_service.process_command(
                s, "Sum of Sales by Category madhye Category chya aivaji NonExistentXYZ ghe.", source="text"
            )
            self.assertFalse(r_bad_col.success)
            self.assertEqual(s.charts[0].x_col, prev_x)

            # A: Rename chart and keep permanent chart_id
            r_a = dashboard_service.process_command(
                s, "Sum of Sales by Category ch nav Sales Vs Category thev.", source="voice"
            )
            self.assertTrue(r_a.success, r_a.message)
            self.assertEqual(s.charts[0].id, id_cat)
            self.assertEqual(s.charts[0].title, "Sales Vs Category")

            # Follow-up without title preserves selection -> targets chart 0 ("Make it vertical")
            r_vert = dashboard_service.process_command(s, "Make it vertical.", source="voice")
            self.assertTrue(r_vert.success, r_vert.message)
            self.assertEqual(s.charts[0].id, id_cat)
            self.assertEqual(s.charts[0].chart_type, "bar")
            self.assertEqual(s.charts[0].orientation, "vertical")

            # I: Delete only the targeted chart by name
            r_i = dashboard_service.process_command(s, "Sales Vs Category delete kar.", source="voice")
            self.assertTrue(r_i.success, r_i.message)
            self.assertEqual(len(s.charts), 1)
            self.assertEqual(s.charts[0].id, id_reg)
            # KPI and dashboard slicer stayed intact!
            self.assertEqual(len(s.kpis), 1)
            self.assertEqual(len(s.filters), 1)
        finally:
            session_manager.clear_session(s.session_id)

    def test_22_strict_chart_renaming_regression(self):
        """
        Regression test for chart renaming bug where 'Change the name of ...'
        must never hijack into Product_Name / CHANGE_GROUPING, must resolve exact targets
        even among similar chart names, and must preserve manual titles during updates.
        """
        csv_content = (
            "Region,Category,Product_Name,Sales,Profit\n"
            "West,Technology,Laptop,500,120\n"
            "East,Furniture,Chair,300,60\n"
            "North,Office Supplies,Paper,700,190\n"
        ).encode("utf-8")

        s = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_content, "rename_reg.csv", s)
            _, _, c1 = dashboard_service.create_chart(s, "bar", "Region", "Sales", agg="sum", title="Sum of Sales by Region")
            _, _, c2 = dashboard_service.create_chart(s, "bar", "Category", "Sales", agg="sum", title="Sum of Sales by Category")
            _, _, c3 = dashboard_service.create_chart(s, "bar", "Product_Name", "Sales", agg="sum", title="Sales by Product_Name")
            _, _, c4 = dashboard_service.create_chart(s, "line", "Region", "Sales", agg="avg", title="Average Sales by Region")
            id1, id2, id3, id4 = c1.id, c2.id, c3.id, c4.id

            # Exact user failing phrase (even with Product_Name in dataset & an earlier improvement clarification!)
            dashboard_service.process_command(s, "Sum of Sales by Region is not looking good.", source="voice")
            self.assertIsNotNone(s.pending_clarification)
            r1 = dashboard_service.process_command(s, "Change the name of Sum of Sales by Region to Sales Vs Region.", source="voice")
            self.assertTrue(r1.success, r1.message)
            self.assertEqual(r1.entities.get("operation"), "UPDATE_CHART_TITLE")
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")
            self.assertEqual(s.charts[0].x_col, "Region")
            self.assertEqual(s.charts[0].y_col, "Sales")
            self.assertEqual(s.charts[3].title, "Average Sales by Region")  # similar-named sibling untouched!

            # Manual title preserved across subsequent sorting/filtering/aggregation updates
            r_sort = dashboard_service.process_command(s, "Sort Sales Vs Region in descending order.", source="voice")
            self.assertTrue(r_sort.success)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")
            r_agg = dashboard_service.process_command(s, "Sales Vs Region cha average kar.", source="voice")
            self.assertTrue(r_agg.success)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")

            # Rename back using exact ASR slip variation ('some of sales by reason' / 'with ...')
            dashboard_service.update_chart(s, id1, new_title="Sum of Sales by Region", new_agg="sum")
            r_asr = dashboard_service.process_command(
                s, "change the name of some of sales by reason with the sales versus reason.", source="voice"
            )
            self.assertTrue(r_asr.success, r_asr.message)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].x_col, "Region")
            self.assertNotIn("Product_Name", s.charts[0].title)

            # Reset title and test all 6 required regression commands cleanly
            dashboard_service.update_chart(s, id1, new_title="Sum of Sales by Region")
            r_en1 = dashboard_service.process_command(s, "Rename Sum of Sales by Region to Sales Vs Region.", source="text")
            self.assertTrue(r_en1.success)
            self.assertEqual(s.charts[0].id, id1)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")

            r_en2 = dashboard_service.process_command(s, "Rename Sum of Sales by Category to Category Analysis.", source="voice")
            self.assertTrue(r_en2.success)
            self.assertEqual(s.charts[1].id, id2)
            self.assertEqual(s.charts[1].title, "Category Analysis")

            r_en3 = dashboard_service.process_command(s, "Rename Sales by Product_Name to Product Sales.", source="voice")
            self.assertTrue(r_en3.success)
            self.assertEqual(s.charts[2].id, id3)
            self.assertEqual(s.charts[2].title, "Product Sales")

            dashboard_service.update_chart(s, id1, new_title="Sum of Sales by Region")
            r_mr = dashboard_service.process_command(s, "Sum of Sales by Region ch nav Sales Vs Region thev.", source="voice")
            self.assertTrue(r_mr.success)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")

            dashboard_service.update_chart(s, id1, new_title="Sum of Sales by Region")
            r_hi = dashboard_service.process_command(s, "Sum of Sales by Region ka naam Sales Vs Region rakho.", source="voice")
            self.assertTrue(r_hi.success)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")

            dashboard_service.update_chart(s, id1, new_title="Sum of Sales by Region")
            r_dev = dashboard_service.process_command(s, "Sum of Sales by Region चे नाव Sales Vs Region ठेवा.", source="voice")
            self.assertTrue(r_dev.success)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")

            # Verify chart 4 ('Average Sales by Region') stayed completely untouched through all renames!
            self.assertEqual(s.charts[3].id, id4)
            self.assertEqual(s.charts[3].title, "Average Sales by Region")

            # Non-matching explicit old title clarifies rather than guessing a column name
            r_bad = dashboard_service.process_command(s, "Rename NonExistent Chart to Foo Bar.", source="voice")
            self.assertTrue(r_bad.requires_clarification)
            self.assertEqual(s.charts[0].title, "Sales Vs Region")
        finally:
            session_manager.clear_session(s.session_id)

    def test_23_rename_never_creates_duplicate_charts(self):
        """
        Verifies with 3 charts that renaming via English, Marathi, Hindi, text, and voice
        strictly routes to CHART_MODIFY / UPDATE_CHART_TITLE, NEVER invokes create_chart,
        keeps chart count and all chart IDs identical, preserves custom titles across chart type
        modifications, and handles re-renaming the same chart.
        """
        from unittest.mock import patch

        csv_content = (
            "Region,Category,State,Sales,Profit\n"
            "West,Technology,Maharashtra,500,120\n"
            "East,Furniture,West Bengal,300,60\n"
            "North,Office Supplies,Delhi,700,190\n"
        ).encode("utf-8")

        s = session_manager.create_session()
        try:
            dataset_service.process_file_bytes(csv_content, "three_charts.csv", s)
            _, _, c1 = dashboard_service.create_chart(s, "bar", "Region", "Sales", agg="sum", title="Sum of Sales by Region")
            _, _, c2 = dashboard_service.create_chart(s, "pie", "Category", "Sales", agg="sum", title="Sum of Sales by Category")
            _, _, c3 = dashboard_service.create_chart(s, "line", "State", "Profit", agg="sum", title="Sum of Profit by State")
            recorded_ids = [c1.id, c2.id, c3.id]
            c1_data_before = list(c1.plotly_spec.get("data") or [])
            c2_data_before = list(c2.plotly_spec.get("data") or [])
            c3_data_before = list(c3.plotly_spec.get("data") or [])

            with patch.object(dashboard_service, "create_chart", wraps=dashboard_service.create_chart) as spy_create:
                # 1 & 4: Rename first chart via text
                r1 = dashboard_service.process_command(s, "Change the name of Sum of Sales by Region to Sales Vs Region.", source="text")
                self.assertTrue(r1.success, r1.message)
                self.assertEqual(r1.intent, "CHART_MODIFY")
                self.assertEqual(r1.entities.get("operation"), "UPDATE_CHART_TITLE")
                self.assertEqual(len(s.charts), 3)
                self.assertEqual([c.id for c in s.charts], recorded_ids)
                self.assertEqual(s.charts[0].title, "Sales Vs Region")
                self.assertEqual(s.charts[0].plotly_spec.get("data"), c1_data_before)

                # 2 & 5: Rename second chart via Marathi voice command
                r2 = dashboard_service.process_command(s, "Sum of Sales by Category चे नाव Category Breakdown ठेवा.", source="voice")
                self.assertTrue(r2.success, r2.message)
                self.assertEqual(r2.intent, "CHART_MODIFY")
                self.assertEqual(r2.entities.get("operation"), "UPDATE_CHART_TITLE")
                self.assertEqual(len(s.charts), 3)
                self.assertEqual([c.id for c in s.charts], recorded_ids)
                self.assertEqual(s.charts[1].title, "Category Breakdown")
                self.assertEqual(s.charts[1].plotly_spec.get("data"), c2_data_before)

                # 3 & 5: Rename third chart via Hindi voice command
                r3 = dashboard_service.process_command(s, "Sum of Profit by State का नाम State Profit View रखो.", source="voice")
                self.assertTrue(r3.success, r3.message)
                self.assertEqual(r3.intent, "CHART_MODIFY")
                self.assertEqual(r3.entities.get("operation"), "UPDATE_CHART_TITLE")
                self.assertEqual(len(s.charts), 3)
                self.assertEqual([c.id for c in s.charts], recorded_ids)
                self.assertEqual(s.charts[2].title, "State Profit View")
                self.assertEqual(s.charts[2].plotly_spec.get("data"), c3_data_before)

                # Edge case: Rename with layout/export words inside new title must NOT trigger layout/export/create
                r_edge = dashboard_service.process_command(s, "Rename Sales Vs Region to Center Region Overview.", source="voice")
                self.assertTrue(r_edge.success, r_edge.message)
                self.assertEqual(r_edge.entities.get("operation"), "UPDATE_CHART_TITLE")
                self.assertEqual(s.charts[0].title, "Center Region Overview")
                self.assertEqual(len(s.charts), 3)

                # 6: Modify a renamed chart's chart type -> must preserve manual title & keep count = 3
                r_type = dashboard_service.process_command(s, "Change Center Region Overview to a line chart.", source="text")
                self.assertTrue(r_type.success, r_type.message)
                self.assertEqual(len(s.charts), 3)
                self.assertEqual([c.id for c in s.charts], recorded_ids)
                self.assertEqual(s.charts[0].chart_type, "line")
                self.assertEqual(s.charts[0].title, "Center Region Overview")

                # 7: Rename the same chart again after type change -> must preserve ID & count = 3
                r_again = dashboard_service.process_command(s, "Update the title of Center Region Overview to Final Sales Trend.", source="voice")
                self.assertTrue(r_again.success, r_again.message)
                self.assertEqual(r_again.intent, "CHART_MODIFY")
                self.assertEqual(r_again.entities.get("operation"), "UPDATE_CHART_TITLE")
                self.assertEqual(len(s.charts), 3)
                self.assertEqual([c.id for c in s.charts], recorded_ids)
                self.assertEqual(s.charts[0].title, "Final Sales Trend")
                self.assertEqual(s.charts[0].chart_type, "line")

                # Ensure create_chart was NEVER invoked during any rename or modification step
                spy_create.assert_not_called()
        finally:
            session_manager.clear_session(s.session_id)

    def test_24_gemini_speech_recognition_and_fallback(self):
        """
        Tests Gemini Speech Recognition endpoint & service orchestration:
        - Security: GEMINI_API_KEY never exposed in /api/voice/status, /api/speech/status, or errors
        - Custom vocabulary includes dataset column names (Item, Sales, Region, Profit)
        - Multilingual voice execution via /api/voice/command & /api/command/voice:
          Hindi, Marathi, Roman Marathi, Hinglish, English follow-up, and rename without duplicate
        - Missing column triggers clarification cleanly
        - Empty/silent audio & unsupported format rejected without API calls
        - Quota/rate-limit failure logs reason and falls back cleanly to Faster-Whisper
        """
        import io
        import struct
        import wave
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services.gemini_transcription import gemini_transcription_service, _sanitize_error

        client = TestClient(app)

        def _make_tone_wav(duration_s: float = 0.4, freq: float = 440.0) -> bytes:
            import math
            sr = 16000
            n = int(sr * duration_s)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                frames = bytearray()
                for i in range(n):
                    val = int(12000 * math.sin(2.0 * math.pi * freq * i / sr))
                    frames.extend(struct.pack("<h", val))
                wf.writeframes(bytes(frames))
            return buf.getvalue()

        def _make_silent_wav(duration_s: float = 0.4) -> bytes:
            sr = 16000
            n = int(sr * duration_s)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(b"\x00\x00" * n)
            return buf.getvalue()

        tone_wav = _make_tone_wav()
        silent_wav = _make_silent_wav()
        fake_secret = "AIzaSyTestSecretKeyNeverLeak123456789"
        self.assertNotIn(fake_secret, _sanitize_error(f"bad key={fake_secret}", fake_secret))

        csv_content = (
            "Region,Category,Item,Sales,Profit\n"
            "West,Technology,Laptop,500,120\n"
            "East,Furniture,Chair,300,60\n"
            "North,Office Supplies,Paper,700,190\n"
        ).encode("utf-8")

        proj = client.post("/api/project/new", json={"project_name": "Gemini Voice Test"}).json()
        sid = proj["session_id"]
        try:
            up = client.post(
                "/api/dataset/upload",
                data={"session_id": sid},
                files={"file": ("voice_ds.csv", csv_content, "text/csv")},
            )
            self.assertEqual(up.status_code, 200)

            # 1. Status endpoint never exposes secret key
            with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret}):
                st = client.get("/api/voice/status").json()
                self.assertTrue(st["gemini_configured"])
                self.assertEqual(st["primary_engine"], "gemini")
                self.assertNotIn(fake_secret, str(st))

            # 2. Empty/silent audio & unsupported format rejected before Gemini call
            with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret}), patch.object(
                gemini_transcription_service, "transcribe_audio_bytes"
            ) as mock_gem:
                r_sil = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("silence.wav", silent_wav, "audio/wav")},
                ).json()
                self.assertFalse(r_sil["success"])
                self.assertEqual(r_sil["details"]["error"], "no_speech")
                mock_gem.assert_not_called()

            ok_bad, _, det_bad = gemini_transcription_service.transcribe_audio_bytes(b"A" * 500, "clip.txt")
            self.assertFalse(ok_bad)
            self.assertEqual(det_bad["error"], "unsupported_format")

            # 3. Custom vocabulary builder includes dataset columns
            vocab = gemini_transcription_service.build_custom_vocabulary(["Region", "Item", "Sales", "Product_Name"])
            self.assertIn("Item", vocab)
            self.assertIn("Product_Name", vocab)
            self.assertIn("Product Name", vocab)

            # 4. Multilingual Gemini primary execution flow (Hindi -> English follow-up -> Marathi rename -> Marathi sort -> Roman Marathi -> Missing col)
            transcripts = [
                "एक बार चार्ट बनाओ, Item और Sales दिखाओ।",
                "Now change it to a pie chart.",
                "या chart चं नाव Sales Comparison कर.",
                "या chart ला descending order मध्ये sort कर.",
                "Region cha pie chart banav.",
                "Show bar chart of Item and Quantity.",
            ]
            call_idx = {"i": 0}
            seen_cols = []

            def _mock_gemini(audio_bytes, filename="audio.wav", language=None, column_names=None):
                seen_cols.append(column_names)
                txt = transcripts[call_idx["i"]]
                call_idx["i"] += 1
                return True, txt, {
                    "engine": "gemini",
                    "model_size": "gemini-transcribe-1",
                    "method": "rest-interactions",
                    "language": language or "auto",
                    "is_uncertain": False,
                    "timings_ms": {"upload_ms": 12.0, "gemini_infer_ms": 80.0, "total_asr_ms": 95.0},
                }

            with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret}), patch.object(
                gemini_transcription_service, "transcribe_audio_bytes", side_effect=_mock_gemini
            ):
                # Step A: Hindi chart creation with 2 columns (Item, Sales)
                r1 = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("cmd1.wav", tone_wav, "audio/wav")},
                ).json()
                self.assertTrue(r1["success"])
                self.assertEqual(r1["details"]["engine"], "gemini")
                self.assertFalse(r1["details"]["fallback_used"])
                cr1 = r1["command_response"]
                self.assertTrue(cr1["success"], cr1["message"])
                charts_1 = cr1["updated_state"]["charts"]
                self.assertEqual(len(charts_1), 1)
                c1_id = charts_1[0]["id"]
                self.assertEqual(charts_1[0]["x_col"], "Item")
                self.assertEqual(charts_1[0]["y_col"], "Sales")
                self.assertIn("Item", seen_cols[0])

                # Step B: Follow-up on same chart ID
                r2 = client.post(
                    "/api/command/voice",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("cmd2.wav", tone_wav, "audio/wav")},
                ).json()
                cr2 = r2["command_response"]
                self.assertTrue(cr2["success"], cr2["message"])
                self.assertEqual(len(cr2["updated_state"]["charts"]), 1)
                self.assertEqual(cr2["updated_state"]["charts"][0]["id"], c1_id)
                self.assertEqual(cr2["updated_state"]["charts"][0]["chart_type"], "pie")

                # Step C: Marathi rename via mixed command ("या chart चं नाव Sales Comparison कर.") — NO duplicate chart!
                r3 = client.post(
                    "/api/command/voice",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("cmd3.wav", tone_wav, "audio/wav")},
                ).json()
                cr3 = r3["command_response"]
                self.assertTrue(cr3["success"], cr3["message"])
                self.assertEqual(cr3["intent"], "CHART_MODIFY")
                self.assertEqual(cr3["entities"]["operation"], "UPDATE_CHART_TITLE")
                self.assertEqual(len(cr3["updated_state"]["charts"]), 1)
                self.assertEqual(cr3["updated_state"]["charts"][0]["id"], c1_id)
                self.assertEqual(cr3["updated_state"]["charts"][0]["title"], "Sales Comparison")

                # Step D: Marathi sort preserves custom title
                r4 = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("cmd4.wav", tone_wav, "audio/wav")},
                ).json()
                cr4 = r4["command_response"]
                self.assertTrue(cr4["success"], cr4["message"])
                self.assertEqual(cr4["updated_state"]["charts"][0]["id"], c1_id)
                self.assertEqual(cr4["updated_state"]["charts"][0]["sort_order"], "desc")
                self.assertEqual(cr4["updated_state"]["charts"][0]["title"], "Sales Comparison")

                # Step E: Roman Marathi creates 2nd chart
                r5 = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("cmd5.wav", tone_wav, "audio/wav")},
                ).json()
                cr5 = r5["command_response"]
                self.assertTrue(cr5["success"], cr5["message"])
                self.assertEqual(len(cr5["updated_state"]["charts"]), 2)
                self.assertEqual(cr5["updated_state"]["charts"][1]["x_col"], "Region")
                self.assertEqual(cr5["updated_state"]["charts"][1]["chart_type"], "pie")

                # Step F: Missing metric 'Revenue' triggers clarification instead of guessing
                r6 = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("cmd6.wav", tone_wav, "audio/wav")},
                ).json()
                cr6 = r6["command_response"]
                self.assertTrue(cr6["requires_clarification"])
                self.assertEqual(len(cr6["updated_state"]["charts"]), 2)

            # 5. Gemini quota/rate-limit error automatically falls back to Faster-Whisper and records reason
            with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret}), patch.object(
                gemini_transcription_service,
                "transcribe_audio_bytes",
                return_value=(
                    False,
                    "",
                    {"error": "rate_limit", "message": "Gemini API quota exceeded.", "fallback_recommended": True},
                ),
            ), patch.object(
                speech_service,
                "transcribe_audio_bytes",
                return_value=(
                    True,
                    "Add a Region slicer.",
                    {"engine": "faster-whisper", "model_size": "small", "is_uncertain": False, "timings_ms": {"total_asr_ms": 110.0}},
                ),
            ) as spy_whisper:
                rf = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("fallback.wav", tone_wav, "audio/wav")},
                ).json()
                spy_whisper.assert_called_once()
                self.assertTrue(rf["success"])
                self.assertTrue(rf["details"]["fallback_used"])
                self.assertEqual(rf["details"]["fallback_reason"], "rate_limit")
                self.assertEqual(rf["details"]["engine"], "faster-whisper")
                self.assertEqual(rf["command_response"]["intent"], "ADD_SLICER")
        finally:
            client.delete(f"/api/session/clear?session_id={sid}")

    def test_18_gemini_diagnostics_steps_parser_and_devanagari_phonetics(self):
        from unittest.mock import patch, MagicMock
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services.gemini_transcription import gemini_transcription_service
        from app.services.normalization_service import normalization_service

        # 1. Dedicated ASR /v1beta/interactions `steps` payload extraction
        sample_steps_payload = {
            "id": "v1_test",
            "status": "completed",
            "model": "gemini-transcribe-1",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": "कॅटेगरीचा पाय चार्ट बनवा.",
                            "annotations": [{"language_code": "mr", "type": "word_info"}],
                        }
                    ],
                }
            ],
        }
        self.assertEqual(
            gemini_transcription_service._extract_interaction_text(sample_steps_payload),
            "कॅटेगरीचा पाय चार्ट बनवा.",
        )

        # 2. General Devanagari phonetic & compound normalization -> Category pie chart
        cols = self.session.dataset_meta.columns
        for raw_cmd in [
            "Category चा pie chart बनवा.",
            "कॅटेगरीचा पाय चार्ट बनवा.",
            "काटेगरी चा पाय चार्ट बनवा.",
            "मला Category चा pie chart पाहिजे.",
        ]:
            norm = normalization_service.normalize(raw_cmd, available_columns=cols)
            self.assertIn("pie chart", norm["normalized_text"])
            res = dashboard_service.process_command(self.session, raw_cmd, source="voice")
            self.assertTrue(res.success, f"Failed for {raw_cmd!r}: {res.message}")
            self.assertEqual(res.intent, "CREATE_CHART")
            self.assertEqual(self.session.charts[-1].chart_type, "pie")
            self.assertEqual(self.session.charts[-1].x_col, "Category")

        # Unclear/garbled column asks clarification cleanly instead of passing full sentence as column name
        res_unclear = dashboard_service.process_command(
            self.session, "क्या ते की जी चा पाई चार्ट बनवा?", source="voice"
        )
        self.assertTrue(res_unclear.requires_clarification)
        self.assertEqual(res_unclear.intent, "AMBIGUOUS")
        self.assertNotIn("does not exist in this dataset", res_unclear.message)

        # 3. /api/voice/test-gemini endpoint never leaks API key and returns structured status
        client = TestClient(app)
        fake_secret = "AIzaSyTestFakeDiagnosticKey999999"
        with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret}), patch(
            "app.services.gemini_transcription.requests.get",
            return_value=MagicMock(status_code=200, json=lambda: {"models": [{"name": "models/gemini-3.5-flash-lite"}]}),
        ), patch.object(
            gemini_transcription_service,
            "_get_client",
            return_value=MagicMock(),
        ), patch.object(
            gemini_transcription_service,
            "_transcribe_via_dedicated_asr",
            return_value=(True, "", {"gemini_status": 200, "method": "rest-interactions"}),
        ):
            r_test = client.get("/api/voice/test-gemini")
            self.assertEqual(r_test.status_code, 200)
            body_txt = r_test.text
            self.assertNotIn(fake_secret, body_txt)
            data = r_test.json()
            self.assertEqual(data["provider"], "gemini")
            self.assertTrue(data["api_key_configured"])
            self.assertTrue(data["api_request_success"])
            self.assertEqual(data["gemini_status"], 200)

        # 4. /api/voice/command returns rich `diagnostics` block with audio duration, mime, provider, raw/norm transcript
        import io as _io
        import wave as _wave
        import numpy as _np

        sid = client.post("/api/project/new", json={"project_name": "Diag Test"}).json()["session_id"]
        try:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
            with open(os.path.join(repo_root, "sample_datasets", "superstore_sales.csv"), "rb") as f:
                client.post(
                    "/api/dataset/upload",
                    data={"session_id": sid},
                    files={"file": ("superstore_sales.csv", f.read(), "text/csv")},
                )
            wav_buf = _io.BytesIO()
            with _wave.open(wav_buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                t_arr = _np.linspace(0, 0.5, 8000, endpoint=False)
                pcm = (_np.sin(2 * _np.pi * 440.0 * t_arr) * 12000).astype(_np.int16)
                wf.writeframes(pcm.tobytes())

            with patch.dict(os.environ, {"GEMINI_API_KEY": fake_secret}), patch.object(
                gemini_transcription_service,
                "transcribe_audio_bytes",
                return_value=(
                    True,
                    "कॅटेगरीचा पाय चार्ट बनवा.",
                    {
                        "engine": "gemini",
                        "model_size": "gemini-transcribe-1",
                        "method": "rest-interactions",
                        "gemini_called": True,
                        "gemini_status": 200,
                        "language": "auto",
                        "is_uncertain": False,
                        "timings_ms": {"total_asr_ms": 95.0},
                    },
                ),
            ):
                rv = client.post(
                    "/api/voice/command",
                    data={"session_id": sid, "language": "auto"},
                    files={"file": ("diag_test.wav", wav_buf.getvalue(), "audio/wav")},
                ).json()
                self.assertTrue(rv["success"])
                diag = rv["diagnostics"]
                self.assertEqual(diag["asr_provider"], "gemini")
                self.assertEqual(diag["model"], "gemini-transcribe-1")
                self.assertTrue(diag["gemini_called"])
                self.assertEqual(diag["gemini_status"], 200)
                self.assertEqual(diag["mime_type"], "audio/wav")
                self.assertAlmostEqual(diag["audio_duration_ms"], 500.0, delta=5.0)
                self.assertEqual(diag["raw_transcript"], "कॅटेगरीचा पाय चार्ट बनवा.")
                self.assertEqual(diag["intent"], "CREATE_CHART")
                self.assertEqual(diag["extracted_columns"], ["Category"])
                self.assertFalse(diag["fallback_used"])
        finally:
            client.delete(f"/api/session/clear?session_id={sid}")


if __name__ == "__main__":
    unittest.main()
