// Simcenter STAR-CCM+ macro: test.java
// Written by Simcenter STAR-CCM+ 17.02.007
package macro;

import java.util.*;
import java.io.File;
import java.io.IOException;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import star.common.*;
import star.base.neo.*;
import star.base.report.*;

public class ExportReportsParams extends StarMacro {

  public void execute() {
    export_reports();
    export_params();
  }

  private void export_reports() {

    Simulation simulation_0 =
      getActiveSimulation();

    ReportManager report_manager = simulation_0.getReportManager();

    Vector<Report> report_vector = report_manager.getObjectsOf(Report.class);

    simulation_0.println("\nExporting report data to " + new File(simulation_0.getSessionDir(), "reports.out").getPath() + "\n");

    PrintWriter writer = null;
    try {
      writer = new PrintWriter(new File(simulation_0.getSessionDir(), "reports.out").getPath(), "UTF-8");

      for (Report _report: report_vector) {
        // One report that can't be evaluated is logged and skipped instead of
        // killing the whole export (same approach as export_params below)
        try {
          _report.printReport();

          String _name = _report.getPresentationName();
          double _value = _report.getReportMonitorValue();
          String _units = _report.getUnits().getPresentationName();

          writer.println(_name + ", " + String.valueOf(_value) + ", " + _units);
        } catch (Exception ex) {
          writer.println(_report.getPresentationName() + ", ERROR, " + ex.getMessage());
          simulation_0.println("Skipped report '" + _report.getPresentationName() + "': " + ex);
        }
      }
    } catch (IOException ex) {
      simulation_0.println(ex);
    } finally {
      if (writer != null) writer.close();
    }

  }

  private void export_params() {

    Simulation simulation_0 =
      getActiveSimulation();

    Vector<ScalarGlobalParameter> scalar_param_vector =
      simulation_0.get(GlobalParameterManager.class).getObjectsOf(ScalarGlobalParameter.class);

    simulation_0.println("\nExporting simulation parameters to " + new File(simulation_0.getSessionDir(), "params.out").getPath() + "\n");

    PrintWriter writer = null;
    try {
      writer = new PrintWriter(new File(simulation_0.getSessionDir(), "params.out").getPath(), "UTF-8");

      for (ScalarGlobalParameter param: scalar_param_vector) {
        String _name = param.getPresentationName();
        // One bad parameter (e.g. an expression that can't be evaluated) is
        // logged and skipped instead of killing the whole export
        try {
          double _value = param.getQuantity().getRawValue();
          String _units = param.getQuantity().getUnits().getPresentationName();
          writer.println(_name + ", " + String.valueOf(_value) + ", " + _units);
        } catch (Exception ex) {
          writer.println(_name + ", ERROR, " + ex.getMessage());
        }
      }
    } catch (IOException ex) {
      simulation_0.println(ex);
    } finally {
      if (writer != null) writer.close();
    }
  }
}
