// Simcenter STAR-CCM+ macro: test.java
// Written by Simcenter STAR-CCM+ 17.02.007
package macro;

import java.util.*;
import java.io.File;
import java.io.BufferedReader;
import java.io.FileReader;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Set;
import java.util.HashSet;

import star.common.*;
import star.base.neo.*;

public class UpdateParamsaoasweep extends StarMacro {

  public void execute() {

    Simulation simulation_0 =
      getActiveSimulation();

    simulation_0.println("\nSETTING USER PARAMETERS:");

    // Read user parameter csv file
    String file = new File(simulation_0.getSessionDir(), "userParams.csv").getPath();
    String delimiter = ",";
    String line;

    List<List<String>> lines = new ArrayList();
    try (BufferedReader br = new BufferedReader(new FileReader(file))) {
        while((line = br.readLine()) != null){
            List<String> values = Arrays.asList(line.split(delimiter));

            // Remove leading/trailing white spaces (in place)
            values.replaceAll(String::trim);

            lines.add(values);
        }
    } catch (Exception ex){
        simulation_0.println(ex);
        throw new Error(ex);
    }

    Vector<ScalarGlobalParameter> scalar_param_vector =
      simulation_0.get(GlobalParameterManager.class).getObjectsOf(ScalarGlobalParameter.class);

    Set<String> matched = new HashSet<String>();

    for (ScalarGlobalParameter param: scalar_param_vector) {
      String _name = param.getPresentationName();

      if (lines.get(0).contains(_name)) {

        int idx = lines.get(0).indexOf(_name);
        double _value = Double.parseDouble(lines.get(1).get(idx));
        String _units = param.getQuantity().getUnits().getPresentationName();

        param.getQuantity().setValue(_value);
        matched.add(_name);

        simulation_0.println(String.format("    %s = %.8g %s", _name, _value, _units));
      }
    }

    // Warn about CSV columns that matched no parameter in the sim (typo, wrong
    // case, stray space...). Such a column is otherwise ignored without a word,
    // leaving the template's value in place.
    for (String col : lines.get(0)) {
      if (col.isEmpty() || col.equalsIgnoreCase("ID") || matched.contains(col)) continue;
      simulation_0.println("    WARNING: CSV column '" + col + "' matches no global parameter in the sim; it was ignored");
    }

    simulation_0.println("");

  }
}
