' ---------------------------------------------------------------- how the steps below are made
' Every Sub and Function here takes an argument. SolidWorks runs the last Sub without one, which is main.
' Lengths come in millimetres and angles in degrees; SolidWorks itself works in metres and radians.

Dim App As Object
Dim Part As Object
Dim Doing As String
Dim StepName As String
Dim StepCount As Long
Dim StepsDone As Long
Dim Halted As Boolean
Dim Skipped As Boolean
Dim Notes As String
Dim NoteCount As Long
Dim AskSize As Boolean
Dim AskDriven As Boolean
Dim Trace As String

' Carry: a step that fails costs what is made from it and no more. Quick: bodies are known by their names too, so that a
' part of a thousand steps does not measure every body at every step. The script of an engine turns both on.
Dim Carry As Boolean
Dim Quick As Boolean
Dim Follows As Long
Dim PlaceRight As Boolean
Dim FarOff As Double
Dim Longer(3) As Double
Dim WideCount As Long
Dim WarnCount As Long
Dim Doubts As String
Dim DoubtCount As Long
Dim LastWant(5) As Double
Dim LastOff As Double
Dim Telling As Boolean
Dim StepLog As String
Dim Known As Object
Dim NewOnes() As Object
Dim NewCount As Long
Dim BodyTags() As Variant
Dim Bases(3) As Object
Dim Planes As Object

Dim FeatureNames() As String
Dim Features() As Object
Dim FeatureCount As Long

Dim BodyNames() As String
Dim BodyKeys() As Variant
Dim BodyCount As Long
Dim Before As Variant
Dim LastFeature As Object

Dim Sketch As Object
Dim SketchPlane As String
Dim SketchOffset As Double
Dim ToSketch As Object
Dim Across As Boolean
Dim Sides() As Object
Dim SideCount As Long
Dim CornerU() As Double
Dim CornerV() As Double
Dim CornerCount As Long
Dim SketchUp() As Boolean
Dim SketchLinks As Long

Dim LinkNames() As String
Dim LinkTexts() As String
Dim LinkWas() As Double
Dim LinkCount As Long

Dim TurnWay As Long
Dim TurnFirst As Long
Dim CoilWay As Long

Dim WayX() As Double
Dim WayY() As Double
Dim WayZ() As Double
Dim WayCount As Long
Dim PieceBent() As Boolean
Dim Pieces() As Variant
Dim PieceCount As Long
Dim CurveAt() As Double
Dim CurveCount As Long

Dim PickNames() As String
Dim PickAt() As Double
Dim PickCount As Long
Dim SparePlane As String
Dim SpareAt() As Double
Dim SpareCount As Long

Dim WantKind() As String
Dim WantX() As Double
Dim WantY() As Double
Dim WantZ() As Double
Dim WantA() As Double
Dim WantB() As Double
Dim WantC() As Double
Dim WantCount As Long

' ---------------------------------------------------------------- messages

Sub Note(ByVal text As String)
    NoteCount = NoteCount + 1
    Notes = Notes & vbCrLf & "- " & text
    Tell "note: " & text
End Sub

' A step that does not measure as in Mirum. What SolidWorks says of a body in the middle of a part can be rough, so one that
' is nearly right waits for the finished part, which is measured finely.
Sub Doubt(ByVal id As String)
    If LastWant(0) > 0 And FarOff < 3 And LastOff < 0.005 * LastWant(0) Then
        DoubtCount = DoubtCount + 1
        Doubts = Doubts & "|" & id
        Tell "step " & id & " is a little off, so the finished part decides"
    Else
        Note "Step """ & id & """ does not have the volume or the place that it has in Mirum. Check it."
    End If
End Sub

' Measures the finished part as finely as SolidWorks can. When it is as in Mirum, so were the steps before it.
Sub Settle(ByVal n As Long)
    Dim keys As Variant
    Dim list As Variant
    Dim good As Boolean
    Dim k As Long
    If DoubtCount = 0 Then
        Exit Sub
    End If
    Telling = True
    keys = AllKeys(0)
    good = False
    If UBound(keys) = 1 And LastWant(0) > 0 And NoteCount = 0 Then
        Tell "the finished part"
        ' The wider limit of a part with curves or threads is for its own last step. This has to be as near as any other.
        If LastWant(4) > 0.0001 * LastWant(0) Then
            LastWant(4) = 0.0001 * LastWant(0)
        End If
        good = Fits(keys, LastWant(0), LastWant(1), LastWant(2), LastWant(3), LastWant(4), LastWant(5))
    End If
    list = Split(Doubts, "|")
    DoubtCount = 0
    For k = 1 To UBound(list)
        If Not good Then
            Note "Step """ & list(k) & """ does not have the volume or the place that it has in Mirum. Check it."
        End If
    Next k
    If good Then
        Tell "it is as in Mirum, so the steps that were a little off count as right"
    End If
End Sub

Sub Tell(ByVal text As String)
    Trace = Trace & text & vbCrLf
End Sub

Sub AddLine(ByVal path As String, ByVal text As String)
    Open path For Append As #1
    Print #1, text
    Close #1
End Sub

Sub Halt(ByVal text As String)
    If Not Halted Then
        Halted = True
        If Carry Then
            Note "Step """ & StepName & """ is missing: " & text
        Else
            Note "Stopped at step """ & StepName & """: " & text
        End If
    End If
End Sub

' For a step that cannot be made because something it is made from is missing already.
Sub Follow(ByVal id As String)
    If Not Halted Then
        If Carry Then
            Halted = True
            Follows = Follows + 1
            Tell "step " & StepName & " needs " & id & ", which is missing"
        Else
            Halt "the body of step """ & id & """ is not there."
        End If
    End If
End Sub

Sub Begin(ByVal id As String)
    StepName = id
    Doing = "starting the step"
    Skipped = False
    Tell "step " & id
    If StepLog <> "" Then
        AddLine StepLog, "  " & id
    End If
    Set LastFeature = Newest("")
    If Not Quick Then
        Before = AllKeys(0)
    End If
End Sub

Sub Done(ByVal n As Long)
    If Halted And Carry Then
        Recover 0
    ElseIf Not Halted And Not Skipped Then
        StepsDone = StepsDone + 1
    End If
End Sub

' Leaves a step that did not work, so that the next one can start.
Sub Recover(ByVal n As Long)
    On Error Resume Next
    Part.SketchManager.AddToDB = False
    Part.ClearSelection2 True
    If Not Part.SketchManager.ActiveSketch Is Nothing Then
        Part.SketchManager.InsertSketch True
    End If
    WantCount = 0
    WayCount = 0
    PieceCount = 0
    CurveCount = 0
    Halted = False
End Sub

Sub Unsupported(ByVal id As String, ByVal why As String)
    StepName = id
    Halt why
End Sub

' ---------------------------------------------------------------- the new part

' Where SolidWorks keeps a default template: 8 for parts (.prtdot) and 9 for assemblies (.asmdot). The loop finds it if a
' version moved it.
Function Template(ByVal usual As Long, ByVal ending As String) As String
    Dim k As Long
    Dim path As String
    Template = ""
    For k = -1 To 40
        path = ""
        On Error Resume Next
        If k = -1 Then
            path = App.GetUserPreferenceStringValue(usual)
        Else
            path = App.GetUserPreferenceStringValue(k)
        End If
        On Error GoTo 0
        If LCase(Right(path, Len(ending))) = ending Then
            Template = path
            Exit Function
        End If
    Next k
End Function

Sub Start(ByVal count As Long)
    Dim path As String
    StepCount = count
    StepName = "new part"
    Doing = "opening a new part"
    Set App = Application.SldWorks
    path = Template(8, ".prtdot")
    Set Part = Nothing
    On Error Resume Next
    If path <> "" Then
        Set Part = App.NewDocument(path, 0, 0, 0)
    End If
    If Part Is Nothing Then
        Set Part = App.NewPart
    End If
    On Error GoTo 0
    If Part Is Nothing Then
        Halt "SolidWorks did not open a new part. Choose a default part template in Tools > Options > Default Templates, then run this again."
        Exit Sub
    End If
    Millimetres 0
    AskNothing 0
End Sub

Sub AskNothing(ByVal n As Long)
    ' Stops the box that asks for a value each time a dimension is added.
    AskSize = App.GetUserPreferenceToggle(10)
    App.SetUserPreferenceToggle 10, False
    ' And the box that asks what to do with a size too many.
    AskDriven = App.GetUserPreferenceToggle(100)
    App.SetUserPreferenceToggle 100, False
End Sub

' Forgets the part before, for a script that makes several.
Sub Forget(ByVal n As Long)
    Dim k As Long
    Halted = False
    Skipped = False
    Notes = ""
    NoteCount = 0
    Follows = 0
    WideCount = 0
    WarnCount = 0
    Doubts = ""
    DoubtCount = 0
    Telling = False
    LastWant(0) = 0
    Trace = ""
    StepsDone = 0
    FeatureCount = 0
    BodyCount = 0
    LinkCount = 0
    WantCount = 0
    WayCount = 0
    PieceCount = 0
    CurveCount = 0
    PickCount = 0
    SpareCount = 0
    NewCount = 0
    Set LastFeature = Nothing
    Set Known = Nothing
    Set Planes = Nothing
    ' What is left here would hold on to the part before, also after it is closed.
    Set Sketch = Nothing
    Set ToSketch = Nothing
    Before = ""
    ReDim Features(0)
    ReDim Sides(0)
    ReDim NewOnes(0)
    ReDim BodyTags(0)
    ReDim BodyKeys(0)
    ReDim Pieces(0)
    For k = 1 To 3
        Set Bases(k) = Nothing
    Next k
    Quick = False
    On Error Resume Next
    Set Known = CreateObject("Scripting.Dictionary")
    Quick = Not Known Is Nothing
    Set Planes = CreateObject("Scripting.Dictionary")
End Sub

' Equations read a plain number in the units of the part, and a new part has the units of its template, such as inches.
' 263 is the unit system of a part and 5 millimetres, grams, seconds. 47 is the unit of length alone, and 0 millimetres.
Sub Millimetres(ByVal n As Long)
    Dim ok As Boolean
    Doing = "setting the units"
    Tell "length unit " & Part.LengthUnit
    On Error Resume Next
    ok = Part.Extension.SetUserPreferenceInteger(263, 0, 5)
    If Part.LengthUnit <> 0 Then
        ok = Part.Extension.SetUserPreferenceInteger(47, 0, 0)
    End If
    If Part.LengthUnit <> 0 Then
        Part.SetUnits 0, 1, 0, 2, False
    End If
    If Part.LengthUnit <> 0 Then
        Part.LengthUnit = 0
    End If
    On Error GoTo 0
    Tell "length unit now " & Part.LengthUnit
    If Part.LengthUnit <> 0 Then
        Note "The part is not in millimetres, so its equations may not work. Choose a millimetre part template in Tools > Options > Default Templates, then run this again."
    End If
End Sub

Sub Restore(ByVal n As Long)
    On Error Resume Next
    App.SetUserPreferenceToggle 10, AskSize
    App.SetUserPreferenceToggle 100, AskDriven
    Part.SketchManager.AddToDB = False
End Sub

' ---------------------------------------------------------------- features

Function Newest(ByVal kind As String) As Object
    Dim f As Object
    Set Newest = Nothing
    ' What is new comes after what was the last one. A long part would be slow to read from its start each time.
    If Not LastFeature Is Nothing Then
        On Error Resume Next
        Set f = LastFeature.GetNextFeature
        On Error GoTo 0
        Do While Not f Is Nothing
            If kind = "" Then
                Set Newest = f
            ElseIf f.GetTypeName2 = kind Then
                Set Newest = f
            End If
            Set f = f.GetNextFeature
        Loop
        If Not Newest Is Nothing Then
            Exit Function
        End If
    End If
    Set f = Part.FirstFeature
    Do While Not f Is Nothing
        If kind = "" Then
            Set Newest = f
        ElseIf f.GetTypeName2 = kind Then
            Set Newest = f
        End If
        Set f = f.GetNextFeature
    Loop
End Function

' The feature a call made. Some calls give nothing back although they worked.
Function Made(ByVal given As Object) As Object
    Dim f As Object
    Set Made = given
    If given Is Nothing Then
        Set f = Newest("")
        If f.Name <> LastFeature.Name Then
            Set Made = f
        End If
    End If
End Function

Sub Keep(ByVal id As String, ByVal f As Object)
    On Error Resume Next
    f.Name = id
    On Error GoTo 0
    FeatureCount = FeatureCount + 1
    ReDim Preserve FeatureNames(FeatureCount)
    ReDim Preserve Features(FeatureCount)
    ReDim Preserve SketchUp(FeatureCount)
    FeatureNames(FeatureCount) = id
    Set Features(FeatureCount) = f
End Sub

Function FeatureIndex(ByVal id As String) As Long
    Dim k As Long
    FeatureIndex = 0
    For k = FeatureCount To 1 Step -1
        If FeatureNames(k) = id Then
            FeatureIndex = k
            Exit For
        End If
    Next k
End Function

Sub Remove(ByVal f As Object)
    Dim ok As Boolean
    Part.ClearSelection2 True
    ok = f.Select2(False, 0)
    ok = Part.Extension.DeleteSelection2(0)
    Part.ClearSelection2 True
End Sub

Sub SelectFeature(ByVal id As String, ByVal more As Boolean, ByVal mark As Long)
    Dim ok As Boolean
    Dim k As Long
    k = FeatureIndex(id)
    If k > 0 Then
        If Features(k) Is Nothing Then
            k = 0
        End If
    End If
    If k = 0 Then
        Follow id
        Exit Sub
    End If
    ok = Features(k).Select2(more, mark)
    If Not ok Then
        Tell "could not select " & id
    End If
End Sub

' ---------------------------------------------------------------- planes and axes

' Where a transform of SolidWorks takes the point x, y, z (metres). Worked out here and not by the MathUtility of
' SolidWorks, which may give no point back when a macro hands it the numbers.
Function Moved(ByVal t As Object, ByVal x As Double, ByVal y As Double, ByVal z As Double) As Variant
    Dim a As Variant
    Dim p(2) As Double
    Dim k As Long
    a = t.ArrayData
    For k = 0 To 2
        p(k) = (x * a(k) + y * a(3 + k) + z * a(6 + k)) * a(12) + a(9 + k)
    Next k
    Moved = p
End Function

' How far along its own direction a plane lies, and which way it faces: 1, 2 or 3 for X, Y or Z. 0 when it is none of
' them, or when SolidWorks does not say.
Function PlaneFaces(ByVal f As Object, ByRef along As Double) As Long
    Dim plane As Object
    Dim t As Object
    Dim o As Variant
    Dim n As Variant
    Dim k As Long
    PlaneFaces = 0
    Doing = "reading a plane"
    Set plane = f.GetSpecificFeature2
    If plane Is Nothing Then
        Tell "nothing behind the plane " & f.Name
        Exit Function
    End If
    Set t = plane.Transform
    If t Is Nothing Then
        Tell "no place given for the plane " & f.Name
        Exit Function
    End If
    o = Moved(t, 0, 0, 0)
    n = Moved(t, 0, 0, 1)
    For k = 0 To 2
        If Abs(Abs(n(k) - o(k)) - 1) < 0.000001 Then
            PlaneFaces = k + 1
            along = o(k)
        End If
    Next k
    Tell "plane " & f.Name & " faces " & PlaneFaces & " at " & along
End Function

Function AxisOf(ByVal plane As String) As Long
    AxisOf = 3
    If plane = "YZ" Then
        AxisOf = 1
    End If
    If plane = "XZ" Then
        AxisOf = 2
    End If
End Function

' Front, Top or Right, found by where it faces, because its name depends on the language of SolidWorks. If SolidWorks does
' not say where its planes are, their order in a new part tells them apart: Front, Top, Right.
Function BasePlane(ByVal axis As Long) As Object
    Dim f As Object
    Dim inOrder As Object
    Dim along As Double
    Dim count As Long
    Set BasePlane = Bases(axis)
    If Not Bases(axis) Is Nothing Then
        Exit Function
    End If
    Set inOrder = Nothing
    count = 0
    Set f = Part.FirstFeature
    Do While Not f Is Nothing
        If f.GetTypeName2 = "RefPlane" Then
            count = count + 1
            If count = 4 - axis Then
                Set inOrder = f
            End If
            If PlaneFaces(f, along) = axis Then
                If Abs(along) < 0.00000001 Then
                    Set BasePlane = f
                    Set Bases(axis) = f
                    Exit Function
                End If
            End If
        End If
        Set f = f.GetNextFeature
    Loop
    Tell "base plane " & axis & " taken by its order"
    Set BasePlane = inOrder
End Function

' A plane at a distance from Front, Top or Right. "at" is the coordinate it must have.
Function OffsetPlane(ByVal id As String, ByVal axis As Long, ByVal at As Double, ByVal expr As String) As Object
    Dim f As Object
    Dim made1 As Object
    Dim along As Double
    Dim turn As Long
    Dim ok As Boolean
    Dim where1 As String
    Set OffsetPlane = Nothing
    ' A plane that is there already does for every sketch in it, unless its distance follows a size of its own. An engine
    ' block has 348 sketches in 40 planes.
    where1 = axis & "|" & at
    If expr = "" And Not Planes Is Nothing Then
        If Planes.Exists(where1) Then
            Set OffsetPlane = Features(FeatureIndex(Planes.Item(where1)))
            Exit Function
        End If
    End If
    For turn = 1 To 2
        Part.ClearSelection2 True
        ok = BasePlane(axis).Select2(False, 0)
        Doing = "making a plane"
        If (at < 0) = (turn = 1) Then
            Set made1 = Part.FeatureManager.InsertRefPlane(264, Abs(at) / 1000, 0, 0, 0, 0)
        Else
            Set made1 = Part.FeatureManager.InsertRefPlane(8, Abs(at) / 1000, 0, 0, 0, 0)
        End If
        Set f = Newest("RefPlane")
        If f.Name <> LastFeature.Name And FeatureIndex(f.Name) = 0 Then
            If PlaneFaces(f, along) = axis Then
                If Abs(along - at / 1000) < 0.0000001 Then
                    Keep id, f
                    Drive f, Abs(at) / 1000, expr, False
                    If expr = "" And Not Planes Is Nothing Then
                        Planes.Add where1, id
                    End If
                    Set OffsetPlane = f
                    Exit Function
                End If
            End If
            Remove f
        End If
    Next turn
End Function

Sub MakeAxis(ByVal id As String, ByVal first As Long, ByVal second As Long)
    Dim ok As Boolean
    StepName = id
    Part.ClearSelection2 True
    ok = BasePlane(first).Select2(False, 0)
    ok = BasePlane(second).Select2(True, 0)
    Doing = "making the axis"
    ok = Part.InsertAxis2(True)
    If Newest("RefAxis") Is Nothing Then
        Halt "SolidWorks did not make the axis."
        Exit Sub
    End If
    Keep id, Newest("RefAxis")
    Part.ClearSelection2 True
End Sub

' ---------------------------------------------------------------- sketches

Function World(ByVal u As Double, ByVal v As Double, ByVal n As Double) As Variant
    Dim p(2) As Double
    If SketchPlane = "XY" Then
        p(0) = u / 1000
        p(1) = v / 1000
        p(2) = n / 1000
    ElseIf SketchPlane = "YZ" Then
        p(0) = n / 1000
        p(1) = u / 1000
        p(2) = v / 1000
    Else
        p(0) = u / 1000
        p(1) = 0 - n / 1000
        p(2) = v / 1000
    End If
    World = p
End Function

' Where a point of the design falls in the open sketch.
Function OnSketch(ByVal u As Double, ByVal v As Double) As Variant
    Dim w As Variant
    w = World(u, v, SketchOffset)
    OnSketch = Moved(ToSketch, w(0), w(1), w(2))
End Function

Sub SketchOn(ByVal id As String, ByVal plane As String, ByVal offset As Double, ByVal planeName As String, ByVal expr As String)
    Dim basis As Object
    Dim ok As Boolean
    Dim a As Variant
    Dim b As Variant
    Dim w As Variant
    Dim at As Double
    Begin id
    SketchPlane = plane
    SketchOffset = offset
    SideCount = 0
    CornerCount = 0
    SketchLinks = LinkCount
    at = offset
    If plane = "XZ" Then
        at = 0 - offset
    End If
    If offset = 0 Then
        Set basis = BasePlane(AxisOf(plane))
    Else
        Set basis = OffsetPlane(planeName, AxisOf(plane), at, expr)
    End If
    If basis Is Nothing Then
        Halt "SolidWorks did not give the plane for this sketch."
        Exit Sub
    End If
    Part.ClearSelection2 True
    ok = basis.Select2(False, 0)
    Doing = "opening the sketch"
    Part.SketchManager.InsertSketch True
    Set Sketch = Part.SketchManager.ActiveSketch
    If Sketch Is Nothing Then
        Halt "SolidWorks did not open a sketch."
        Exit Sub
    End If
    CurveCount = 0
    Set ToSketch = Sketch.ModelToSketchTransform
    a = OnSketch(0, 0)
    b = OnSketch(1000, 0)
    Across = Abs(b(0) - a(0)) > 0.5
    If Abs(a(2)) > 0.0000001 Then
        Halt "the sketch is not on the plane it was meant for."
        Exit Sub
    End If
    w = World(0, 0, offset + 1000)
    b = Moved(ToSketch, w(0), w(1), w(2))
    FeatureCount = FeatureCount + 1
    ReDim Preserve FeatureNames(FeatureCount)
    ReDim Preserve Features(FeatureCount)
    ReDim Preserve SketchUp(FeatureCount)
    FeatureNames(FeatureCount) = id
    SketchUp(FeatureCount) = b(2) > 0
    Part.ClearSelection2 True
    Part.SketchManager.AddToDB = True
End Sub

Sub Corner(ByVal u As Double, ByVal v As Double)
    CornerCount = CornerCount + 1
    ReDim Preserve CornerU(CornerCount)
    ReDim Preserve CornerV(CornerCount)
    CornerU(CornerCount) = u
    CornerV(CornerCount) = v
End Sub

Sub AddSide(ByVal made1 As Object)
    If made1 Is Nothing Then
        Halt "SolidWorks did not draw side " & (SideCount + 1) & " of the sketch."
        Exit Sub
    End If
    SideCount = SideCount + 1
    ReDim Preserve Sides(SideCount)
    Set Sides(SideCount) = made1
End Sub

Sub LineSide(ByVal first As Long, ByVal second As Long)
    Dim a As Variant
    Dim b As Variant
    Doing = "drawing a line"
    If Halted Then
        Exit Sub
    End If
    a = OnSketch(CornerU(first), CornerV(first))
    b = OnSketch(CornerU(second), CornerV(second))
    AddSide Part.SketchManager.CreateLine(a(0), a(1), 0, b(0), b(1), 0)
End Sub

Sub ArcSide(ByVal first As Long, ByVal u As Double, ByVal v As Double, ByVal second As Long)
    Dim a As Variant
    Dim b As Variant
    Dim m As Variant
    Doing = "drawing an arc"
    If Halted Then
        Exit Sub
    End If
    a = OnSketch(CornerU(first), CornerV(first))
    b = OnSketch(CornerU(second), CornerV(second))
    m = OnSketch(u, v)
    AddSide Part.SketchManager.Create3PointArc(a(0), a(1), 0, b(0), b(1), 0, m(0), m(1), 0)
End Sub

Sub CircleSide(ByVal u As Double, ByVal v As Double, ByVal radius As Double)
    Dim c As Variant
    Doing = "drawing a circle"
    If Halted Then
        Exit Sub
    End If
    c = OnSketch(u, v)
    AddSide Part.SketchManager.CreateCircleByRadius(c(0), c(1), 0, radius / 1000)
End Sub

' The next point of a free curve, between its two corners.
Sub CurvePoint(ByVal u As Double, ByVal v As Double)
    Dim p As Variant
    If Halted Then
        Exit Sub
    End If
    p = OnSketch(u, v)
    CurveCount = CurveCount + 1
    ReDim Preserve CurveAt(3 * CurveCount + 2)
    CurveAt(3 * CurveCount) = p(0)
    CurveAt(3 * CurveCount + 1) = p(1)
    CurveAt(3 * CurveCount + 2) = 0
End Sub

' A free curve from corner to corner through the points that were given.
Sub CurveSide(ByVal first As Long, ByVal second As Long)
    Dim p As Variant
    Dim given As Variant
    Dim made1 As Object
    Dim turn As Long
    Doing = "drawing a curve"
    If Halted Then
        Exit Sub
    End If
    p = OnSketch(CornerU(first), CornerV(first))
    CurveAt(0) = p(0)
    CurveAt(1) = p(1)
    CurveAt(2) = 0
    CurvePoint CornerU(second), CornerV(second)
    given = CurveAt
    Set made1 = Nothing
    For turn = 1 To 3
        If made1 Is Nothing Then
            On Error Resume Next
            If turn = 3 Then
                Set made1 = Part.SketchManager.CreateSpline((given))
            Else
                Set made1 = Part.SketchManager.CreateSpline2((given), turn = 1)
            End If
            On Error GoTo 0
        End If
    Next turn
    CurveCount = 0
    AddSide made1
End Sub

' Holds an outline where it is drawn, when it has too many sides or too free a shape to give each corner its size.
Sub FixSketch(ByVal n As Long)
    Dim all As Variant
    Dim k As Long
    Dim ok As Boolean
    Doing = "fixing the sketch"
    If Halted Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    For k = 1 To SideCount
        ok = Sides(k).Select4(True, Nothing)
    Next k
    all = Sketch.GetSketchPoints2
    If IsArray(all) Then
        For k = LBound(all) To UBound(all)
            ok = all(k).Select4(True, Nothing)
        Next k
    End If
    Part.SketchAddConstraints "sgFIXED"
    Part.ClearSelection2 True
End Sub

' The points of the open sketch at one place. Gives how many there are.
Function PointsAt(ByVal u As Double, ByVal v As Double, ByRef found() As Object) As Long
    Dim all As Variant
    Dim p As Variant
    Dim k As Long
    Dim n As Long
    n = 0
    p = OnSketch(u, v)
    all = Sketch.GetSketchPoints2
    If IsArray(all) Then
        For k = LBound(all) To UBound(all)
            If Abs(all(k).X - p(0)) + Abs(all(k).Y - p(1)) < 0.0000002 Then
                n = n + 1
                ReDim Preserve found(n)
                Set found(n) = all(k)
            End If
        Next k
    End If
    PointsAt = n
End Function

' Ties the ends of neighbouring sides together, so that they move as one corner.
Sub JoinCorners(ByVal n As Long)
    Dim j As Long
    Dim k As Long
    Dim count As Long
    Dim ok As Boolean
    Dim found() As Object
    Doing = "joining the corners of the sketch"
    If Halted Then
        Exit Sub
    End If
    Part.SketchManager.AddToDB = False
    For k = 1 To CornerCount
        count = PointsAt(CornerU(k), CornerV(k), found)
        If count > 1 Then
            Part.ClearSelection2 True
            For j = 1 To count
                ok = found(j).Select4(True, Nothing)
            Next j
            Part.SketchAddConstraints "sgMERGEPOINTS"
        End If
    Next k
    Part.ClearSelection2 True
End Sub

' Keeps a side level (the same v at both ends) or upright (the same u).
Sub KeepStraight(ByVal side As Long, ByVal level As Boolean)
    Dim ok As Boolean
    Doing = "keeping a side straight"
    If Halted Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    ok = Sides(side).Select4(False, Nothing)
    If level = Across Then
        Part.SketchAddConstraints "sgHORIZONTAL2D"
    Else
        Part.SketchAddConstraints "sgVERTICAL2D"
    End If
    Part.ClearSelection2 True
End Sub

Function Origin(ByVal n As Long) As Object
    Dim f As Object
    Dim points As Variant
    Set Origin = Nothing
    Set f = Part.FirstFeature
    Do While Not f Is Nothing
        If f.GetTypeName2 = "OriginProfileFeature" Then
            points = f.GetSpecificFeature2.GetSketchPoints2
            If IsArray(points) Then
                Set Origin = points(LBound(points))
            End If
            Exit Function
        End If
        Set f = f.GetNextFeature
    Loop
End Function

' The size from the origin to a point of the sketch, along u or v. At zero there is no size to give, so the point is
' lined up with the origin instead. "which" tells apart points in one place, such as the centres of two arcs. SolidWorks
' 2027 gives such arcs one centre between them, and then it is that one.
Sub Place(ByVal u As Double, ByVal v As Double, ByVal alongU As Boolean, ByVal which As Long, ByVal expr As String)
    Dim found() As Object
    Dim ok As Boolean
    Dim shown As Object
    Dim at As Double
    Dim w As Variant
    Dim flat As Boolean
    Dim here As Long
    Doing = "sizing the sketch"
    If Halted Then
        Exit Sub
    End If
    here = PointsAt(u, v, found)
    If here = 0 Then
        Tell "no point to size at " & u & ", " & v
        Exit Sub
    End If
    If here > which Then
        here = which
    End If
    at = v
    If alongU Then
        at = u
    End If
    flat = (alongU = Across)
    Part.ClearSelection2 True
    ok = found(here).Select4(False, Nothing)
    ok = Origin(0).Select4(True, Nothing)
    If Abs(at) < 0.0000001 Then
        If flat Then
            Part.SketchAddConstraints "sgVERTICALPOINTS2D"
        Else
            Part.SketchAddConstraints "sgHORIZONTALPOINTS2D"
        End If
    Else
        w = World(u / 2 + 3, v / 2 + 3, SketchOffset)
        If flat Then
            Set shown = Part.AddHorizontalDimension2(w(0), w(1), w(2))
        Else
            Set shown = Part.AddVerticalDimension2(w(0), w(1), w(2))
        End If
        SketchSize shown, Abs(at) / 1000, expr
    End If
    Part.ClearSelection2 True
End Sub

' A size that is needed only when arcs round one place have a centre each. With one centre between them it would be a size
' too many, because each arc then keeps the distance of its ends from there.
Sub PlaceApart(ByVal cu As Double, ByVal cv As Double, ByVal arcs As Long, ByVal u As Double, ByVal v As Double, ByVal alongU As Boolean, ByVal which As Long, ByVal expr As String)
    Dim found() As Object
    If Halted Then
        Exit Sub
    End If
    If PointsAt(cu, cv, found) >= arcs Then
        Place u, v, alongU, which, expr
    End If
End Sub

Sub CircleSize(ByVal u As Double, ByVal v As Double, ByVal diameter As Double, ByVal expr As String)
    Dim ok As Boolean
    Dim w As Variant
    Doing = "sizing a circle"
    If Halted Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    ok = Sides(1).Select4(False, Nothing)
    w = World(u + diameter, v + diameter, SketchOffset)
    SketchSize Part.AddDimension2(w(0), w(1), w(2)), diameter / 1000, expr
    Part.ClearSelection2 True
End Sub

Function DimensionOf(ByVal shown As Object) As Object
    Set DimensionOf = Nothing
    On Error Resume Next
    Set DimensionOf = shown.GetDimension2(0)
    If DimensionOf Is Nothing Then
        Set DimensionOf = shown.GetDimension
    End If
End Function

Sub SketchSize(ByVal shown As Object, ByVal reads As Double, ByVal expr As String)
    Dim d As Object
    If shown Is Nothing Then
        Tell "a size was not added"
        Exit Sub
    End If
    Set d = DimensionOf(shown)
    If Abs(d.SystemValue - reads) > 0.0000001 Then
        Tell "a size reads " & d.SystemValue & " and not " & reads
        Exit Sub
    End If
    If expr <> "" Then
        AddLink d.Name, expr, d.SystemValue
    End If
End Sub

Sub EndSketch(ByVal n As Long)
    Dim f As Object
    Dim k As Long
    Doing = "closing the sketch"
    If Halted Then
        Exit Sub
    End If
    Part.SketchManager.AddToDB = False
    Part.ClearSelection2 True
    Part.SketchManager.InsertSketch True
    Set f = Newest("ProfileFeature")
    If f Is Nothing Then
        Halt "SolidWorks did not keep the sketch."
        Exit Sub
    End If
    On Error Resume Next
    f.Name = StepName
    On Error GoTo 0
    Set Features(FeatureCount) = f
    ' The sizes were added before the sketch had its name.
    For k = SketchLinks + 1 To LinkCount
        If InStr(LinkNames(k), "@") = 0 Then
            LinkNames(k) = LinkNames(k) & "@" & f.Name
        End If
    Next k
    Part.ClearSelection2 True
End Sub

' ---------------------------------------------------------------- bodies

' A body is known by its volume and the place of its centre, because SolidWorks makes a new one at each step.
Function KeyOf(ByVal body As Object) As Variant
    Dim m As Variant
    Dim key(3) As Double
    m = body.GetMassProperties(1)
    key(0) = m(3)
    key(1) = m(0)
    key(2) = m(1)
    key(3) = m(2)
    KeyOf = key
End Function

Function AllKeys(ByVal n As Long) As Variant
    Dim bodies As Variant
    Dim keys() As Variant
    Dim k As Long
    Dim count As Long
    count = 0
    ReDim keys(0)
    bodies = Part.GetBodies2(0, False)
    If IsArray(bodies) Then
        For k = LBound(bodies) To UBound(bodies)
            count = count + 1
            ReDim Preserve keys(count)
            keys(count) = KeyOf(bodies(k))
        Next k
    End If
    AllKeys = keys
End Function

Function SameKey(ByVal a As Variant, ByVal b As Variant) As Boolean
    SameKey = False
    If Abs(a(0) - b(0)) <= 0.000001 * Abs(a(0)) Then
        If Abs(a(1) - b(1)) + Abs(a(2) - b(2)) + Abs(a(3) - b(3)) < 0.000001 Then
            SameKey = True
        End If
    End If
End Function

Function BodyIndex(ByVal id As String) As Long
    Dim k As Long
    BodyIndex = 0
    For k = BodyCount To 1 Step -1
        If BodyNames(k) = id Then
            BodyIndex = k
            Exit For
        End If
    Next k
End Function

Sub KeepBodies(ByVal id As String, ByVal keys As Variant)
    Dim k As Long
    k = BodyIndex(id)
    If k = 0 Then
        BodyCount = BodyCount + 1
        ReDim Preserve BodyNames(BodyCount)
        ReDim Preserve BodyKeys(BodyCount)
        ReDim Preserve BodyTags(BodyCount)
        k = BodyCount
    End If
    BodyNames(k) = id
    BodyKeys(k) = keys
    BodyTags(k) = NoTags(0)
End Sub

Function NoTags(ByVal n As Long) As Variant
    Dim tags() As String
    ReDim tags(0)
    NoTags = tags
End Function

' Whether there are bodies of this step to work with.
Function Has(ByVal id As String) As Boolean
    Dim k As Long
    Has = False
    k = BodyIndex(id)
    If k > 0 Then
        Has = UBound(BodyKeys(k)) > 0
    End If
End Function

' The same, for a step that cannot go on without them.
Function Ready(ByVal id As String) As Boolean
    Ready = Has(id) And Not Halted
    If Not Has(id) Then
        Follow id
    End If
End Function

' And for the sketch or the axis of a step.
Function Drawn(ByVal id As String) As Boolean
    Dim k As Long
    Drawn = False
    k = FeatureIndex(id)
    If k > 0 Then
        Drawn = Not Features(k) Is Nothing
    End If
    If Not Drawn Then
        Follow id
    End If
End Function

' Gives one step the bodies of another.
Sub SameBodies(ByVal id As String, ByVal source As String)
    Dim keys As Variant
    Dim tags As Variant
    ' Copies, because Basic locks an array while one of its elements is handed on, and KeepBodies makes these longer.
    keys = BodyKeys(BodyIndex(source))
    tags = BodyTags(BodyIndex(source))
    KeepBodies id, keys
    BodyTags(BodyIndex(id)) = tags
End Sub

' Writes down what SolidWorks calls the bodies of a step that has just been named.
Sub TagBodies(ByVal id As String, ByVal a As String, ByVal b As String)
    Dim tags() As String
    Dim old As Variant
    Dim j As Long
    Dim k As Long
    Dim turn As Long
    If Not Quick Then
        Exit Sub
    End If
    For turn = 1 To 2
        k = 0
        If turn = 1 And a <> "" Then
            k = BodyIndex(a)
        ElseIf turn = 2 And b <> "" Then
            k = BodyIndex(b)
        End If
        If k > 0 Then
            old = BodyTags(k)
            For j = 1 To UBound(old)
                If Known.Exists(old(j)) Then
                    Known.Remove old(j)
                End If
            Next j
        End If
    Next turn
    ReDim tags(NewCount)
    For k = 1 To NewCount
        tags(k) = NewOnes(k).Name
        If Known.Exists(tags(k)) Or tags(k) = "" Then
            Slow "two bodies are called " & tags(k)
            Exit Sub
        End If
        Known.Add tags(k), BodyKeys(BodyIndex(id))(k)
    Next k
    BodyTags(BodyIndex(id)) = tags
End Sub

' Stops going by names, when they turn out not to tell bodies apart. Measuring every body is slow, but always right.
Sub Slow(ByVal why As String)
    Quick = False
    Before = AllKeys(0)
    Tell "bodies are measured from here on, because " & why
End Sub

' Marks the bodies that have the keys of one step, one body for each key, and gives how many there are.
Function MarkBodies(ByVal bodies As Variant, ByVal id As String, ByRef taken() As Boolean, ByRef found() As Object) As Long
    Dim keys As Variant
    Dim key As Variant
    Dim used() As Boolean
    Dim j As Long
    Dim k As Long
    Dim n As Long
    n = 0
    keys = BodyKeys(BodyIndex(id))
    ReDim used(UBound(keys))
    For j = LBound(bodies) To UBound(bodies)
        key = KeyOf(bodies(j))
        For k = 1 To UBound(keys)
            If Not used(k) And Not taken(j) Then
                If SameKey(keys(k), key) Then
                    used(k) = True
                    taken(j) = True
                    n = n + 1
                    ReDim Preserve found(n)
                    Set found(n) = bodies(j)
                End If
            End If
        Next k
    Next j
    MarkBodies = n
End Function

' The bodies a step left behind, as they are now. A body that is used twice has a copy in the very same place, so "other"
' names the step whose bodies are spoken for.
Function BodiesOf(ByVal id As String, ByVal other As String, ByRef found() As Object) As Long
    Dim bodies As Variant
    Dim taken() As Boolean
    Dim tags As Variant
    Dim keys As Variant
    Dim key As Variant
    Dim want1 As Object
    Dim at As Long
    Dim k As Long
    Dim n As Long
    BodiesOf = 0
    at = BodyIndex(id)
    If at = 0 Then
        Exit Function
    End If
    bodies = Part.GetBodies2(0, False)
    If Quick And IsArray(bodies) Then
        tags = BodyTags(at)
        keys = BodyKeys(at)
        n = 0
        Set want1 = CreateObject("Scripting.Dictionary")
        For k = 1 To UBound(tags)
            want1.Add tags(k), k
        Next k
        For k = LBound(bodies) To UBound(bodies)
            If want1.Exists(bodies(k).Name) Then
                n = n + 1
                ReDim Preserve found(n)
                Set found(n) = bodies(k)
            End If
        Next k
        If n = UBound(keys) And n > 0 Then
            ' One of them is measured, to see that the names still hold.
            key = KeyOf(found(1))
            If SameKey(keys(want1.Item(found(1).Name)), key) Then
                BodiesOf = n
                Exit Function
            End If
        End If
        Slow "the bodies of " & id & " are not where their names say"
    End If
    If IsArray(bodies) Then
        ReDim taken(UBound(bodies))
        If other <> "" Then
            n = MarkBodies(bodies, other, taken, found)
        End If
        BodiesOf = MarkBodies(bodies, id, taken, found)
    End If
End Function

' What is there now, less what was there before the step and was not used up by it ("a" and "b" name what was).
Function NewKeys(ByVal a As String, ByVal b As String) As Variant
    Dim now1 As Variant
    Dim gone() As Boolean
    Dim fresh() As Boolean
    Dim keys() As Variant
    Dim spent As Variant
    Dim id As String
    Dim turn As Long
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Doing = "measuring the bodies"
    If Quick Then
        NewKeys = NamedKeys(a, b)
        Exit Function
    End If
    now1 = AllKeys(0)
    ReDim gone(UBound(Before))
    ReDim fresh(UBound(now1))
    For turn = 1 To 2
        id = a
        If turn = 2 Then
            id = b
        End If
        If id <> "" Then
            spent = BodyKeys(BodyIndex(id))
            For j = 1 To UBound(spent)
                For k = 1 To UBound(Before)
                    If Not gone(k) Then
                        If SameKey(spent(j), Before(k)) Then
                            gone(k) = True
                            Exit For
                        End If
                    End If
                Next k
            Next j
        End If
    Next turn
    For k = 1 To UBound(now1)
        fresh(k) = True
    Next k
    For j = 1 To UBound(Before)
        If Not gone(j) Then
            For k = 1 To UBound(now1)
                If fresh(k) Then
                    If SameKey(Before(j), now1(k)) Then
                        fresh(k) = False
                        Exit For
                    End If
                End If
            Next k
        End If
    Next j
    n = 0
    ReDim keys(0)
    For k = 1 To UBound(now1)
        If fresh(k) Then
            n = n + 1
            ReDim Preserve keys(n)
            keys(n) = now1(k)
        End If
    Next k
    NewKeys = keys
End Function

Sub CountUp(ByVal list As Object, ByVal name As String, ByVal more As Long)
    Dim n As Long
    n = 0
    If list.Exists(name) Then
        n = list.Item(name)
        list.Remove name
    End If
    list.Add name, n + more
End Sub

Function CountOf(ByVal list As Object, ByVal name As String) As Long
    CountOf = 0
    If list.Exists(name) Then
        CountOf = list.Item(name)
    End If
End Function

' The same by name: every body that was not there, and those of the steps that were used up if they are still there.
Function NamedKeys(ByVal a As String, ByVal b As String) As Variant
    Dim bodies As Variant
    Dim keys() As Variant
    Dim name As String
    Dim spentA As Object
    Dim seen As Object
    Dim key As Variant
    Dim old As Boolean
    Dim k As Long
    NewCount = 0
    ReDim keys(0)
    Set spentA = TagsOf(a, b)
    bodies = Part.GetBodies2(0, False)
    If IsArray(bodies) Then
        Set seen = CreateObject("Scripting.Dictionary")
        For k = LBound(bodies) To UBound(bodies)
            CountUp seen, bodies(k).Name, 1
        Next k
        For k = LBound(bodies) To UBound(bodies)
            name = bodies(k).Name
            old = Known.Exists(name) And Not spentA.Exists(name)
            If Not old Or CountOf(seen, name) > 1 Then
                key = KeyOf(bodies(k))
                If old Then
                    ' Two bodies with one name: the one that was there still measures what it did.
                    old = SameKey(Known.Item(name), key)
                End If
            End If
            If Not old Then
                NewCount = NewCount + 1
                ReDim Preserve keys(NewCount)
                ReDim Preserve NewOnes(NewCount)
                keys(NewCount) = key
                Set NewOnes(NewCount) = bodies(k)
            End If
        Next k
    End If
    NamedKeys = keys
End Function

Function TagsOf(ByVal a As String, ByVal b As String) As Object
    Dim all As Object
    Dim tags As Variant
    Dim turn As Long
    Dim at As Long
    Dim k As Long
    Set all = CreateObject("Scripting.Dictionary")
    For turn = 1 To 2
        at = 0
        If turn = 1 And a <> "" Then
            at = BodyIndex(a)
        ElseIf turn = 2 And b <> "" Then
            at = BodyIndex(b)
        End If
        If at > 0 Then
            tags = BodyTags(at)
            For k = 1 To UBound(tags)
                If Not all.Exists(tags(k)) Then
                    all.Add tags(k), k
                End If
            Next k
        End If
    Next turn
    Set TagsOf = all
End Function

' Whether bodies have the volume (mm3) and the centre (mm) that Mirum measured in its own copy of the part. The two are
' judged apart: PlaceRight says whether the centre is where it should be, and FarOff how far away it is, to tell which way
' round a step has to go. A volume that is a little off says nothing about that. Longer is more room along an axis: a thread
' is long for its volume, and a little more or less of it at one end moves its centre by a share of that length.
Function Fits(ByVal keys As Variant, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double) As Boolean
    Dim v As Double
    Dim cx As Double
    Dim cy As Double
    Dim cz As Double
    Dim k As Long
    Dim fine As Variant
    Dim off As Double
    Dim wide As Boolean
    Fits = False
    PlaceRight = False
    FarOff = 1000000
    LastOff = 1000000000
    LastWant(0) = volume
    LastWant(1) = x
    LastWant(2) = y
    LastWant(3) = z
    LastWant(4) = slack
    LastWant(5) = reach
    For k = 1 To UBound(keys)
        v = v + keys(k)(0)
        cx = cx + keys(k)(0) * keys(k)(1)
        cy = cy + keys(k)(0) * keys(k)(2)
        cz = cz + keys(k)(0) * keys(k)(3)
    Next k
    If v > 0 Then
        Tell "volume " & v * 1000000000# & " (Mirum " & volume & "), centre " & cx / v * 1000 & " " & cy / v * 1000 & " " & cz / v * 1000 & " (Mirum " & x & " " & y & " " & z & ")"
        wide = slack > 0.00011 * volume
        PlaceRight = InPlace(cx / v, cy / v, cz / v, x, y, z, reach)
        off = Abs(v * 1000000000# - volume)
        ' A centre that is nearly there is measured again too, and the quick one of a camshaft was 0.8 mm out. One that is
        ' further off went the other way round.
        If (PlaceRight And (off > slack Or off > 0.0001 * volume)) Or (Not PlaceRight And (FarOff < 30 * reach Or FarOff < 3)) Then
            fine = Finely(keys, v)
            If fine(0) > 0 Then
                Tell "measured finely: volume " & fine(0) * 1000000000# & ", centre " & fine(1) * 1000 & " " & fine(2) * 1000 & " " & fine(3) * 1000
                PlaceRight = InPlace(fine(1), fine(2), fine(3), x, y, z, reach)
                off = Abs(fine(0) * 1000000000# - volume)
            ElseIf wide Then
                ' The quick measurement alone was up to 0.03 % out where the shape itself could not be 0.0003 % out.
                off = off / 2
            End If
        End If
        LastOff = off
        If PlaceRight And off <= slack Then
            Fits = True
            If wide And off > 0.0001 * volume Then
                WideCount = WideCount + 1
                Tell "within the wider limit for spirals, curves and smooth lofts"
            End If
        End If
    End If
End Function

' Whether a centre (m) is where Mirum has it (mm), and how far off it is.
Function InPlace(ByVal cx As Double, ByVal cy As Double, ByVal cz As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal reach As Double) As Boolean
    Dim a As Double
    Dim b As Double
    Dim c As Double
    a = Abs(cx * 1000 - x)
    b = Abs(cy * 1000 - y)
    c = Abs(cz * 1000 - z)
    FarOff = a + b + c
    InPlace = a <= reach + Longer(1) And b <= reach + Longer(2) And c <= reach + Longer(3)
End Function

' The volume and the centre of the bodies with these keys, as finely as SolidWorks can measure, or a volume of 0 when it
' does not. What a body says of itself is quick but rough on curved faces: it put the centre of a turned one 0.001 mm off
' its own axis.
Function Finely(ByVal keys As Variant, ByVal rough As Double) As Variant
    Dim bodies As Variant
    Dim m As Variant
    Dim got As Variant
    Dim key(3) As Double
    Dim status As Long
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Dim ok As Boolean
    Dim used() As Boolean
    Dim data As Object
    key(0) = 0
    Finely = key
    bodies = Part.GetBodies2(0, False)
    If Not IsArray(bodies) Then
        Exit Function
    End If
    ReDim used(UBound(keys))
    On Error Resume Next
    Part.ClearSelection2 True
    n = 0
    For j = LBound(bodies) To UBound(bodies)
        m = KeyOf(bodies(j))
        For k = 1 To UBound(keys)
            If Not used(k) Then
                If SameKey(keys(k), m) Then
                    used(k) = True
                    n = n + 1
                    Set data = Part.SelectionManager.CreateSelectData
                    data.Mark = 0
                    ok = bodies(j).Select2(True, data)
                    Exit For
                End If
            End If
        Next k
    Next j
    If n = UBound(keys) Then
        ' A part of one body needs no selection.
        got = Part.Extension.GetMassProperties2(2, status, UBound(bodies) > LBound(bodies))
    End If
    On Error GoTo 0
    Part.ClearSelection2 True
    If IsArray(got) Then
        ' It has to be about the same bodies.
        If Abs(got(3) - rough) < 0.01 * rough Then
            key(0) = got(3)
            key(1) = got(0)
            key(2) = got(1)
            key(3) = got(2)
            Finely = key
        Else
            Tell "the fine measurement was of something else: " & got(3) * 1000000000# & " with " & n & " bodies picked"
        End If
    Else
        Tell "no fine measurement, with " & n & " of " & UBound(keys) & " bodies picked"
    End If
End Function

Sub SelectBodies(ByVal id As String, ByVal mark As Long, ByVal other As String)
    Dim found() As Object
    Dim data As Object
    Dim ok As Boolean
    Dim k As Long
    Dim n As Long
    Doing = "selecting bodies"
    If Halted Then
        Exit Sub
    End If
    n = BodiesOf(id, other, found)
    For k = 1 To n
        Set data = Part.SelectionManager.CreateSelectData
        data.Mark = mark
        ok = found(k).Select2(True, data)
    Next k
    If n = 0 Then
        Follow id
    End If
End Sub

' Ends a step that gives bodies: names it, checks it and says so when it is not what Mirum made. "a" and "b" name the steps
' whose bodies it used up.
Sub Finish(ByVal id As String, ByVal f As Object, ByVal keys As Variant, ByVal good As Boolean, ByVal a As String, ByVal b As String)
    Keep id, f
    KeepBodies id, keys
    TagBodies id, a, b
    If Not good Then
        Doubt id
    End If
    Part.ClearSelection2 True
End Sub

' ---------------------------------------------------------------- extrude and revolve

' Whether a step that can go two ways goes the second way in this try. The second try does, and the third takes the better
' of the two.
Function Other(ByVal turn As Long, ByVal offOne As Double) As Boolean
    Other = turn = 2 Or (turn = 3 And FarOff < offOne)
End Function

Sub Extrude(ByVal id As String, ByVal profile As String, ByVal depth As Double, ByVal expr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim back As Boolean
    Dim good As Boolean
    Dim offOne As Double
    Begin id
    If Not Drawn(profile) Then
        Exit Sub
    End If
    For turn = 1 To 3
        back = (SketchUp(FeatureIndex(profile)) = Other(turn, offOne))
        Part.ClearSelection2 True
        SelectFeature profile, False, 0
        Doing = "making the extrude"
        Set f = Part.FeatureManager.FeatureExtrusion3(True, False, back, 0, 0, depth / 1000, 0, False, False, False, False, 0, 0, False, False, False, False, False, True, True, 0, 0, False)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the extrude."
            Exit Sub
        End If
        keys = NewKeys("", "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If PlaceRight Or turn = 3 Then
            Exit For
        End If
        If turn = 1 Then
            offOne = FarOff
        End If
        Remove f
    Next turn
    Finish id, f, keys, good, "", ""
    Drive f, depth / 1000, expr, False
End Sub

Sub Revolve(ByVal id As String, ByVal profile As String, ByVal axis As String, ByVal angle As Double, ByVal expr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim turned As Double
    Dim good As Boolean
    Dim offOne As Double
    Begin id
    If Not Drawn(profile) Then
        Exit Sub
    End If
    turned = angle * Atn(1) / 45
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectFeature profile, False, 0
        SelectFeature axis, True, 16
        Doing = "making the revolve"
        Set f = Part.FeatureManager.FeatureRevolve2(True, True, False, False, Other(turn, offOne), False, 0, 0, turned, 0, False, False, 0, 0, 0, 0, 0, False, True, True)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the revolve."
            Exit Sub
        End If
        keys = NewKeys("", "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If PlaceRight Or turn = 3 Then
            Exit For
        End If
        If turn = 1 Then
            offOne = FarOff
        End If
        Remove f
    Next turn
    Finish id, f, keys, good, "", ""
    Drive f, turned, expr, False
End Sub

' ---------------------------------------------------------------- patterns

Sub PatternAround(ByVal id As String, ByVal target As String, ByVal axis As String, ByVal count As Long, ByVal angle As Double, ByVal countExpr As String, ByVal angleExpr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim turned As Double
    Dim good As Boolean
    Dim offOne As Double
    Begin id
    If Not Ready(target) Then
        Exit Sub
    End If
    turned = angle * Atn(1) / 45
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectFeature axis, False, 1
        SelectBodies target, 256, ""
        Doing = "making the pattern"
        Set f = Part.FeatureManager.FeatureCircularPattern5(count, turned, Other(turn, offOne), "NULL", False, False, False, False, False, False, 1, 0, "NULL", False)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the pattern."
            Exit Sub
        End If
        keys = NewKeys(target, "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If PlaceRight Or turn = 3 Then
            Exit For
        End If
        If turn = 1 Then
            offOne = FarOff
        End If
        Remove f
    Next turn
    Finish id, f, keys, good, target, ""
    Drive f, count, countExpr, False
    Drive f, turned, angleExpr, False
End Sub

Sub PatternAlong(ByVal id As String, ByVal target As String, ByVal axis As String, ByVal count As Long, ByVal spacing As Double, ByVal countExpr As String, ByVal spacingExpr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Dim good As Boolean
    Dim offOne As Double
    Begin id
    If Not Ready(target) Then
        Exit Sub
    End If
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectFeature axis, False, 1
        SelectBodies target, 256, ""
        Doing = "making the pattern"
        Set f = Part.FeatureManager.FeatureLinearPattern5(count, spacing / 1000, 1, 0, Other(turn, offOne), False, "NULL", "NULL", False, False, False, False, False, False, False, False, False, False, 0, 0, False, False)
        Set f = Made(f)
        If f Is Nothing Then
            Halt "SolidWorks did not make the pattern."
            Exit Sub
        End If
        keys = NewKeys(target, "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If PlaceRight Or turn = 3 Then
            Exit For
        End If
        If turn = 1 Then
            offOne = FarOff
        End If
        Remove f
    Next turn
    Finish id, f, keys, good, target, ""
    Drive f, count, countExpr, False
    Drive f, spacing / 1000, spacingExpr, False
End Sub

' ---------------------------------------------------------------- joining and cutting bodies

' "how" is what SolidWorks calls the three kinds of Combine: 15903 adds, 15902 takes away, 15901 keeps what is shared.
Sub Combine(ByVal id As String, ByVal how As Long, ByVal target As String, ByVal tool As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim good As Boolean
    Begin id
    If Carry And Has(target) And how <> 15901 And Not Has(tool) Then
        ' Nothing to add or to take away, because it is missing already.
        SameBodies id, target
        Skipped = True
        Follows = Follows + 1
        Exit Sub
    End If
    If Not Ready(target) Or Not Ready(tool) Then
        Exit Sub
    End If
    good = CombineAll(id, how, target, tool, 1)
    If Halted Then
        Exit Sub
    End If
    If good And volume > 0 Then
        If Not Fits(BodyKeys(BodyIndex(id)), volume, x, y, z, slack, reach) Then
            Doubt id
        End If
    End If
    Part.ClearSelection2 True
End Sub

' One Combine for all the bodies. If SolidWorks refuses that, half of them and then the other half, down to the one that
' it cannot do. That one is left out and named. Gives whether all of them went in.
Function CombineAll(ByVal id As String, ByVal how As Long, ByVal target As String, ByVal tool As String, ByVal depth As Long) As Boolean
    Dim f As Object
    Dim keys As Variant
    Dim tags As Variant
    Dim first() As Variant
    Dim second() As Variant
    Dim firstTags() As String
    Dim secondTags() As String
    Dim k As Long
    Dim n As Long
    Dim half As Long
    Dim good As Boolean
    CombineAll = False
    Reasons ""
    Set f = OneCombine(how, target, tool)
    If Halted Then
        Exit Function
    End If
    If Not f Is Nothing Then
        keys = NewKeys(target, tool)
        Finish id, f, keys, True, target, tool
        CombineAll = True
        Exit Function
    End If
    keys = BodyKeys(BodyIndex(tool))
    n = UBound(keys)
    If how = 15901 Or (n = 1 And Not Carry) Then
        Halt "SolidWorks did not combine the bodies."
        Exit Function
    End If
    If n = 1 Then
        Reasons "the piece at " & Spot(keys(1))
        If MovedApart(id, how, target, tool) Then
            CombineAll = True
            Exit Function
        End If
        Note "Step """ & id & """ is made without one piece, because SolidWorks did not combine it. The piece is at " & Spot(keys(1)) & " (mm)."
        DropBodies tool
        SameBodies id, target
        Exit Function
    End If
    tags = BodyTags(BodyIndex(tool))
    half = Int(n / 2)
    ReDim first(half)
    ReDim second(n - half)
    ReDim firstTags(0)
    ReDim secondTags(0)
    If UBound(tags) = n Then
        ReDim firstTags(half)
        ReDim secondTags(n - half)
    End If
    For k = 1 To n
        If k <= half Then
            first(k) = keys(k)
            If UBound(tags) = n Then
                firstTags(k) = tags(k)
            End If
        Else
            second(k - half) = keys(k)
            If UBound(tags) = n Then
                secondTags(k - half) = tags(k)
            End If
        End If
    Next k
    KeepBodies id & "_a" & depth, first
    BodyTags(BodyIndex(id & "_a" & depth)) = firstTags
    KeepBodies id & "_b" & depth, second
    BodyTags(BodyIndex(id & "_b" & depth)) = secondTags
    good = CombineAll(id & "_" & depth, how, target, id & "_a" & depth, depth + 1)
    If Halted Then
        Exit Function
    End If
    Begin id
    CombineAll = CombineAll(id, how, id & "_" & depth, id & "_b" & depth, depth + 1) And good
End Function

' SolidWorks refuses a body that touches itself along a line or in a point, because its wall would have no thickness there.
' Two hundredths of a millimetre are enough to open such a place or to part it. Each way is tried, and the body goes back
' when it does not help.
Function MovedApart(ByVal id As String, ByVal how As Long, ByVal target As String, ByVal tool As String) As Boolean
    Dim f As Object
    Dim m As Object
    Dim keys As Variant
    Dim wasKeys As Variant
    Dim wasTags As Variant
    Dim at(3) As Double
    Dim apart As String
    Dim where1 As String
    Dim turn As Long
    Dim k As Long
    MovedApart = False
    apart = tool & "_apart"
    wasKeys = BodyKeys(BodyIndex(tool))
    wasTags = BodyTags(BodyIndex(tool))
    where1 = Spot(wasKeys(1))
    For turn = 1 To 6
        For k = 1 To 3
            at(k) = 0
        Next k
        k = Int((turn + 1) / 2)
        at(k) = 0.00002 * (4 * k - 2 * turn - 1)
        Begin apart
        Part.ClearSelection2 True
        SelectBodies tool, 1, ""
        If Halted Then
            Exit Function
        End If
        Set m = Part.FeatureManager.InsertMoveCopyBody2(at(1), at(2), at(3), 0, 0, 0, 0, 0, 0, 0, False, 0)
        Set m = Made(m)
        If m Is Nothing Then
            Begin id
            Exit Function
        End If
        keys = NewKeys(tool, "")
        Finish apart, m, keys, True, tool, ""
        Begin id
        Set f = OneCombine(how, target, apart)
        If Not f Is Nothing Then
            keys = NewKeys(target, apart)
            Finish id, f, keys, True, target, apart
            Tell "the piece at " & where1 & " only just touched, so it is moved by " & at(1) * 1000 & ", " & at(2) * 1000 & ", " & at(3) * 1000 & " mm"
            MovedApart = True
            Exit Function
        End If
        ' Back to how it was, with the names that SolidWorks gives its bodies then.
        Remove m
        FeatureCount = FeatureCount - 1
        If Quick Then
            keys = BodyTags(BodyIndex(apart))
            For k = 1 To UBound(keys)
                Known.Remove keys(k)
            Next k
            For k = 1 To UBound(wasTags)
                Known.Add wasTags(k), wasKeys(k)
            Next k
        End If
        KeepBodies tool, wasKeys
        BodyTags(BodyIndex(tool)) = wasTags
        Begin id
    Next turn
End Function

Function Spot(ByVal key As Variant) As String
    Spot = Int(key(1) * 10000 + 0.5) / 10 & ", " & Int(key(2) * 10000 + 0.5) / 10 & ", " & Int(key(3) * 10000 + 0.5) / 10
End Function

' Takes away bodies that could not be used, so that they do not stay behind in the part.
Sub DropBodies(ByVal id As String)
    Dim f As Object
    Dim tags As Variant
    Dim k As Long
    On Error Resume Next
    Part.ClearSelection2 True
    SelectBodies id, 0, ""
    Set f = Part.FeatureManager.InsertDeleteBody2(False)
    Part.ClearSelection2 True
    If Quick Then
        tags = BodyTags(BodyIndex(id))
        For k = 1 To UBound(tags)
            Known.Remove tags(k)
        Next k
    Else
        Before = AllKeys(0)
    End If
End Sub

Function OneCombine(ByVal how As Long, ByVal target As String, ByVal tool As String) As Object
    Dim f As Object
    Dim mains() As Object
    Dim others() As Object
    Dim list() As Object
    Dim given As Variant
    Dim n As Long
    Dim m As Long
    Dim k As Long
    Set OneCombine = Nothing
    Part.ClearSelection2 True
    If how = 15902 Then
        SelectBodies target, 1, ""
    Else
        SelectBodies target, 2, ""
    End If
    SelectBodies tool, 2, target
    If Halted Then
        Exit Function
    End If
    Doing = "combining the bodies"
    Set f = Part.FeatureManager.InsertCombineFeature(how, Nothing, Nothing)
    Set f = Made(f)
    If f Is Nothing Then
        ' The other documented way: the bodies themselves instead of a selection.
        Part.ClearSelection2 True
        n = BodiesOf(target, "", mains)
        m = BodiesOf(tool, target, others)
        If how = 15902 Then
            ReDim list(m - 1)
            For k = 1 To m
                Set list(k - 1) = others(k)
            Next k
            given = list
            Set f = Part.FeatureManager.InsertCombineFeature(how, mains(1), (given))
        Else
            ReDim list(n + m - 1)
            For k = 1 To n
                Set list(k - 1) = mains(k)
            Next k
            For k = 1 To m
                Set list(n + k - 1) = others(k)
            Next k
            given = list
            Set f = Part.FeatureManager.InsertCombineFeature(how, Nothing, (given))
        End If
        Set f = Made(f)
    End If
    Part.ClearSelection2 True
    Set OneCombine = f
End Function

' A second body in the same place, for a design that uses one body twice.
Sub CopyBody(ByVal id As String, ByVal source As String)
    Dim f As Object
    Dim keys As Variant
    Begin id
    If Not Ready(source) Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    SelectBodies source, 1, ""
    Set f = Part.FeatureManager.InsertMoveCopyBody2(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, True, 1)
    Set f = Made(f)
    keys = NewKeys("", "")
    If f Is Nothing Or UBound(keys) = 0 Then
        Halt "SolidWorks did not copy the body of step """ & source & """, which this design uses twice."
        Exit Sub
    End If
    Finish id, f, keys, True, "", ""
End Sub

' ---------------------------------------------------------------- taking several bodies as one

' "ids" are the steps whose bodies go together, with a bar between them. SolidWorks has no step for this and needs none: the
' steps that use the group pick all of its bodies.
Sub GroupBodies(ByVal id As String, ByVal ids As String)
    Dim names As Variant
    Dim keys() As Variant
    Dim tags() As String
    Dim one As Variant
    Dim called As Variant
    Dim at As Long
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Dim m As Long
    If StepName <> id Then
        StepName = id
        Skipped = False
    End If
    names = Split(ids, "|")
    ReDim keys(0)
    ReDim tags(0)
    For j = LBound(names) To UBound(names)
        If Has(names(j)) Then
            at = BodyIndex(names(j))
            one = BodyKeys(at)
            called = BodyTags(at)
            For k = 1 To UBound(one)
                n = n + 1
                ReDim Preserve keys(n)
                keys(n) = one(k)
            Next k
            For k = 1 To UBound(called)
                m = m + 1
                ReDim Preserve tags(m)
                tags(m) = called(k)
            Next k
        ElseIf Not Carry Then
            Halt "the body of step """ & names(j) & """ is not there."
            Exit Sub
        End If
    Next j
    If n = 0 Then
        Follow names(LBound(names))
        Exit Sub
    End If
    KeepBodies id, keys
    BodyTags(BodyIndex(id)) = tags
End Sub

' ---------------------------------------------------------------- turning and moving bodies

' Where a point goes when it is turned about the X, Y or Z axis of the part (1, 2 or 3). Radians, the way a right hand
' curls round the axis.
Function TurnedPoint(ByVal axis As Long, ByVal by As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double) As Variant
    Dim p(2) As Double
    p(0) = x
    p(1) = y
    p(2) = z
    If axis = 1 Then
        p(1) = y * Cos(by) - z * Sin(by)
        p(2) = y * Sin(by) + z * Cos(by)
    ElseIf axis = 2 Then
        p(0) = x * Cos(by) + z * Sin(by)
        p(2) = z * Cos(by) - x * Sin(by)
    Else
        p(0) = x * Cos(by) - y * Sin(by)
        p(1) = x * Sin(by) + y * Cos(by)
    End If
    TurnedPoint = p
End Function

Function RawTurn(ByVal slot As Long, ByVal by As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal copies As Boolean) As Object
    Dim a(3) As Double
    Dim f As Object
    Dim count As Long
    a(slot) = by
    count = 0
    If copies Then
        count = 1
    End If
    Doing = "turning the body"
    Set f = Part.FeatureManager.InsertMoveCopyBody2(0, 0, 0, 0, x, y, z, a(1), a(2), a(3), copies, count)
    Set RawTurn = Made(f)
End Function

' The help pages do not say which way SolidWorks turns, and they name the three angles in another order than SolidWorks 2027
' takes them: there the first is about Z and the last about X. Other versions may differ. So
' the first body that has to turn is turned about a point beside it once, to see where it goes, and that is taken back.
Sub LearnTurn(ByVal source As String)
    Dim keys As Variant
    Dim was As Variant
    Dim p As Variant
    Dim f As Object
    Dim slot As Long
    Dim way As Long
    Dim ok As Boolean
    TurnWay = 1
    TurnFirst = 1
    was = BodyKeys(BodyIndex(source))
    Part.ClearSelection2 True
    SelectBodies source, 1, ""
    Set f = RawTurn(1, 0.5, was(1)(1), was(1)(2) + 0.2, was(1)(3) + 0.1, True)
    If Halted Or f Is Nothing Then
        Tell "could not try a turn"
        Exit Sub
    End If
    keys = NewKeys("", "")
    ok = False
    If UBound(keys) > 0 Then
        For slot = 1 To 3
            For way = -1 To 1 Step 2
                p = TurnedPoint(slot, 0.5 * way, 0, -0.2, -0.1)
                If Abs(p(0) + was(1)(1) - keys(1)(1)) + Abs(p(1) + 0.2 + was(1)(2) - keys(1)(2)) + Abs(p(2) + 0.1 + was(1)(3) - keys(1)(3)) < 0.0001 Then
                    TurnWay = way
                    TurnFirst = slot
                    ok = True
                End If
            Next way
        Next slot
    End If
    Tell "turns go " & TurnWay & ", the first angle is about axis " & TurnFirst & ", sure " & ok
    Remove f
End Sub

' Turns bodies about the X, Y or Z axis of the part. With "copies" the ones it started from stay.
Sub TurnBody(ByVal id As String, ByVal source As String, ByVal copies As Boolean, ByVal axis As Long, ByVal angle As Double, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim spent As String
    Dim slot As Long
    Dim turn As Long
    Dim good As Boolean
    Dim offOne As Double
    Begin id
    If Not Ready(source) Then
        Exit Sub
    End If
    If TurnWay = 0 Then
        LearnTurn source
        If Halted Then
            Exit Sub
        End If
    End If
    spent = source
    If copies Then
        spent = ""
    End If
    slot = axis
    If TurnFirst = 3 Then
        slot = 4 - axis
    End If
    For turn = 1 To 3
        Part.ClearSelection2 True
        SelectBodies source, 1, ""
        Set f = RawTurn(slot, TurnWay * angle * Atn(1) / 45, 0, 0, 0, copies)
        If f Is Nothing Then
            Halt "SolidWorks did not turn the body."
            Exit Sub
        End If
        keys = NewKeys(spent, "")
        good = Fits(keys, volume, x, y, z, slack, reach)
        If PlaceRight Or turn = 3 Or (turn = 2 And FarOff <= offOne) Then
            Exit For
        End If
        offOne = FarOff
        Remove f
        TurnWay = 0 - TurnWay
    Next turn
    Finish id, f, keys, good, spent, ""
End Sub

' Moves bodies along a straight way.
Sub ShiftBody(ByVal id As String, ByVal source As String, ByVal copies As Boolean, ByVal dx As Double, ByVal dy As Double, ByVal dz As Double, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim spent As String
    Dim count As Long
    Begin id
    If Not Ready(source) Then
        Exit Sub
    End If
    spent = source
    count = 0
    If copies Then
        spent = ""
        count = 1
    End If
    Part.ClearSelection2 True
    SelectBodies source, 1, ""
    Doing = "moving the body"
    Set f = Part.FeatureManager.InsertMoveCopyBody2(dx / 1000, dy / 1000, dz / 1000, 0, 0, 0, 0, 0, 0, 0, copies, count)
    Set f = Made(f)
    If f Is Nothing Then
        Halt "SolidWorks did not move the body."
        Exit Sub
    End If
    keys = NewKeys(spent, "")
    Finish id, f, keys, Fits(keys, volume, x, y, z, slack, reach), spent, ""
End Sub

' ---------------------------------------------------------------- threads and springs

' The point of a body that is furthest one way, in metres. False when SolidWorks does not say.
Function Furthest(ByVal body As Object, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByRef px As Double, ByRef py As Double, ByRef pz As Double) As Boolean
    Dim ok As Boolean
    Furthest = False
    On Error Resume Next
    ok = body.GetExtremePoint(x, y, z, px, py, pz)
    Furthest = ok
End Function

' Sweeps a sketch along a helix. "ring" is the sketch of the circle that the helix stands on; sx, sy, sz is where the helix
' starts. Seen from there, the coil is furthest out a quarter turn on. "crest" is how far along the axis that is, as the
' middle of the first and the last time, and "other" is where it would be if the coil went round the other way.
Sub Coil(ByVal id As String, ByVal profile As String, ByVal ring As String, ByVal helix As String, ByVal axis As Long, ByVal pitch As Double, ByVal turns As Double, ByVal right1 As Boolean, ByVal sx As Double, ByVal sy As Double, ByVal sz As Double, ByVal crest As Double, ByVal other As Double, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim h As Object
    Dim t As Object
    Dim p As Variant
    Dim keys As Variant
    Dim start As Double
    Dim angle As Double
    Dim attempt As Long
    Dim k As Long
    Dim back As Boolean
    Dim clock As Boolean
    Dim best As Long
    Dim offBest As Double
    Dim good As Boolean
    Begin id
    If Not Drawn(profile) Or Not Drawn(ring) Then
        Exit Sub
    End If
    Set t = Features(FeatureIndex(ring)).GetSpecificFeature2.ModelToSketchTransform
    p = Moved(t, sx / 1000, sy / 1000, sz / 1000)
    start = AngleOf(p(0), p(1))
    offBest = 1000000
    For attempt = 0 To 8
        k = (CoilWay + attempt) Mod 8
        If attempt = 8 Then
            k = best
        End If
        back = (k Mod 2) = 1
        If Not SketchUp(FeatureIndex(ring)) Then
            back = Not back
        End If
        clock = (Int(k / 2) Mod 2) = 1
        If Not right1 Then
            clock = Not clock
        End If
        angle = start
        If k > 3 Then
            angle = 8 * Atn(1) - start
        End If
        Set LastFeature = Nothing
        Set LastFeature = Newest("")
        Part.ClearSelection2 True
        SelectFeature ring, False, 0
        Doing = "making the helix"
        Part.InsertHelix back, clock, False, False, 0, 0, pitch / 1000, turns, 0, angle
        Set h = Made(Nothing)
        If h Is Nothing Then
            Halt "SolidWorks did not make the helix."
            Exit Sub
        End If
        On Error Resume Next
        h.Name = helix
        On Error GoTo 0
        Set LastFeature = h
        Part.ClearSelection2 True
        SelectFeature profile, False, 1
        good = h.Select2(True, 4)
        Doing = "sweeping along the helix"
        Set f = Part.FeatureManager.InsertProtrusionSwept4(False, False, 0, False, False, 0, 0, False, 0, 0, 0, 0, False, True, True, 0, True, False, 0, 0)
        Set f = Made(f)
        good = False
        If Not f Is Nothing Then
            keys = NewKeys("", "")
            Longer(axis) = slack / volume * pitch * turns
            good = Fits(keys, volume, x, y, z, slack, reach)
            Longer(axis) = 0
            If PlaceRight Then
                If GoesRound(axis, sx, sy, sz, crest, other) Then
                    CoilWay = k
                    Exit For
                End If
                good = False
                FarOff = FarOff + 1
            End If
            If FarOff < offBest Then
                offBest = FarOff
                best = k
            End If
        End If
        If attempt < 8 Then
            If Not f Is Nothing Then
                Remove f
            End If
            Remove h
        End If
    Next attempt
    If f Is Nothing Then
        Remove h
        Halt "SolidWorks did not sweep the sketch along the helix."
        Exit Sub
    End If
    Keep helix, h
    Finish id, f, keys, good, "", ""
End Sub

Function AngleOf(ByVal u As Double, ByVal v As Double) As Double
    If Abs(u) > Abs(v) Then
        AngleOf = Atn(v / u)
        If u < 0 Then
            AngleOf = AngleOf + 4 * Atn(1)
        End If
    Else
        AngleOf = 2 * Atn(1) - Atn(u / v)
        If v < 0 Then
            AngleOf = AngleOf + 4 * Atn(1)
        End If
    End If
    If AngleOf < 0 Then
        AngleOf = AngleOf + 8 * Atn(1)
    End If
End Function

' Whether the body that was just made goes round its axis the way it should. A spring has the same volume and nearly the
' same centre either way.
Function GoesRound(ByVal axis As Long, ByVal sx As Double, ByVal sy As Double, ByVal sz As Double, ByVal crest As Double, ByVal other As Double) As Boolean
    Dim body As Object
    Dim at(3) As Double
    Dim px As Double
    Dim py As Double
    Dim pz As Double
    Dim n(3) As Double
    Dim s(3) As Double
    Dim q(3) As Double
    Dim size As Double
    Dim found As Double
    Dim way As Long
    Dim k As Long
    GoesRound = True
    If crest = other Then
        Exit Function
    End If
    Set body = TheNewBody(0)
    If body Is Nothing Then
        Exit Function
    End If
    n(axis) = 1
    s(1) = sx
    s(2) = sy
    s(3) = sz
    s(axis) = 0
    size = Sqr(s(1) * s(1) + s(2) * s(2) + s(3) * s(3))
    ' A quarter turn on from where it starts.
    q(1) = (n(2) * s(3) - n(3) * s(2)) / size
    q(2) = (n(3) * s(1) - n(1) * s(3)) / size
    q(3) = (n(1) * s(2) - n(2) * s(1)) / size
    found = 0
    For way = -1 To 1 Step 2
        If Not Furthest(body, q(1) + way * 0.0001 * n(1), q(2) + way * 0.0001 * n(2), q(3) + way * 0.0001 * n(3), px, py, pz) Then
            Tell "could not see which way the coil goes round"
            Exit Function
        End If
        at(1) = px
        at(2) = py
        at(3) = pz
        found = found + at(axis) * 500
    Next way
    GoesRound = Abs(found - crest) < Abs(found - other)
    Tell "furthest out at " & found & " (Mirum " & crest & ", the other way round " & other & ")"
End Function

Function TheNewBody(ByVal n As Long) As Object
    Dim bodies As Variant
    Dim k As Long
    Set TheNewBody = Nothing
    If Quick Then
        If NewCount = 1 Then
            Set TheNewBody = NewOnes(1)
        End If
        Exit Function
    End If
    ' The last body is the one that was made last.
    bodies = Part.GetBodies2(0, False)
    If IsArray(bodies) Then
        Set TheNewBody = bodies(UBound(bodies))
    End If
End Function

' ---------------------------------------------------------------- pipes

Sub WayPoint(ByVal x As Double, ByVal y As Double, ByVal z As Double)
    WayCount = WayCount + 1
    ReDim Preserve WayX(WayCount)
    ReDim Preserve WayY(WayCount)
    ReDim Preserve WayZ(WayCount)
    WayX(WayCount) = x / 1000
    WayY(WayCount) = y / 1000
    WayZ(WayCount) = z / 1000
End Sub

' One side of the way as it is when its corners are rounded: a straight one from the last point to this one, or with a
' point in the middle an arc.
Sub WayPiece(ByVal bent As Boolean, ByVal ax As Double, ByVal ay As Double, ByVal az As Double, ByVal mx As Double, ByVal my As Double, ByVal mz As Double, ByVal bx As Double, ByVal by1 As Double, ByVal bz As Double)
    PieceCount = PieceCount + 1
    ReDim Preserve PieceBent(PieceCount)
    ReDim Preserve Pieces(PieceCount)
    PieceBent(PieceCount) = bent
    Pieces(PieceCount) = Nine(ax, ay, az, mx, my, mz, bx, by1, bz)
End Sub

Function Nine(ByVal a As Double, ByVal b As Double, ByVal c As Double, ByVal d As Double, ByVal e As Double, ByVal f As Double, ByVal g As Double, ByVal h As Double, ByVal i As Double) As Variant
    Dim p(8) As Double
    p(0) = a / 1000
    p(1) = b / 1000
    p(2) = c / 1000
    p(3) = d / 1000
    p(4) = e / 1000
    p(5) = f / 1000
    p(6) = g / 1000
    p(7) = h / 1000
    p(8) = i / 1000
    Nine = p
End Function

' Ties together the ends that are in one place, in a sketch in space.
Sub JoinEnds(ByVal n As Long)
    Dim all As Variant
    Dim j As Long
    Dim k As Long
    Dim ok As Boolean
    Dim again As Boolean
    Dim attempt As Long
    For attempt = 1 To 200
        again = False
        all = Part.SketchManager.ActiveSketch.GetSketchPoints2
        For j = LBound(all) To UBound(all)
            For k = j + 1 To UBound(all)
                If Not again Then
                    If Abs(all(j).X - all(k).X) + Abs(all(j).Y - all(k).Y) + Abs(all(j).Z - all(k).Z) < 0.0000002 Then
                        Part.ClearSelection2 True
                        ok = all(j).Select4(True, Nothing)
                        ok = all(k).Select4(True, Nothing)
                        Part.SketchAddConstraints "sgMERGEPOINTS"
                        again = True
                    End If
                End If
            Next k
        Next j
        If Not again Then
            Exit For
        End If
    Next attempt
    Part.ClearSelection2 True
End Sub

' Draws the way of a pipe as a sketch in space: from corner to corner, with each corner rounded. If SolidWorks does not round
' them, the straight sides and the arcs one by one. "long1" is how long the way is.
Sub PipeWay(ByVal id As String, ByVal bend As Double, ByVal long1 As Double)
    Dim sides1() As Object
    Dim arc As Object
    Dim f As Object
    Dim segments As Variant
    Dim far As Double
    Dim turn As Long
    Dim k As Long
    Dim ok As Boolean
    Dim good As Boolean
    Begin id
    For turn = 1 To 2
        good = True
        Doing = "drawing the way of the pipe"
        Part.ClearSelection2 True
        Part.SketchManager.Insert3DSketch True
        If Part.SketchManager.ActiveSketch Is Nothing Then
            Halt "SolidWorks did not open a sketch in space."
            Exit Sub
        End If
        Part.SketchManager.AddToDB = True
        If turn = 1 Then
            ReDim sides1(WayCount)
            For k = 2 To WayCount
                Set sides1(k) = Part.SketchManager.CreateLine(WayX(k - 1), WayY(k - 1), WayZ(k - 1), WayX(k), WayY(k), WayZ(k))
                If sides1(k) Is Nothing Then
                    good = False
                End If
            Next k
            Part.SketchManager.AddToDB = False
            If good Then
                JoinEnds 0
                For k = 2 To WayCount - 1
                    Part.ClearSelection2 True
                    ok = sides1(k).Select4(False, Nothing)
                    ok = sides1(k + 1).Select4(True, Nothing)
                    Set arc = Nothing
                    On Error Resume Next
                    Set arc = Part.SketchManager.CreateFillet(bend / 1000, 1)
                    On Error GoTo 0
                    If arc Is Nothing Then
                        good = False
                    End If
                Next k
            End If
        Else
            For k = 1 To PieceCount
                If PieceBent(k) Then
                    Set arc = Part.SketchManager.Create3PointArc(Pieces(k)(0), Pieces(k)(1), Pieces(k)(2), Pieces(k)(6), Pieces(k)(7), Pieces(k)(8), Pieces(k)(3), Pieces(k)(4), Pieces(k)(5))
                Else
                    Set arc = Part.SketchManager.CreateLine(Pieces(k)(0), Pieces(k)(1), Pieces(k)(2), Pieces(k)(6), Pieces(k)(7), Pieces(k)(8))
                End If
                If arc Is Nothing Then
                    good = False
                End If
            Next k
            Part.SketchManager.AddToDB = False
            JoinEnds 0
        End If
        far = 0
        segments = Part.SketchManager.ActiveSketch.GetSketchSegments
        If IsArray(segments) Then
            For k = LBound(segments) To UBound(segments)
                far = far + segments(k).GetLength
            Next k
        End If
        Tell "way " & turn & " is " & far * 1000 & " long (Mirum " & long1 & ")"
        If Abs(far * 1000 - long1) > 0.0001 * long1 Then
            good = False
        End If
        Part.ClearSelection2 True
        Part.SketchManager.Insert3DSketch True
        Set f = Made(Nothing)
        If good And Not f Is Nothing Then
            Exit For
        End If
        If Not f Is Nothing Then
            Remove f
        End If
    Next turn
    WayCount = 0
    PieceCount = 0
    If Not good Or f Is Nothing Then
        Halt "SolidWorks did not draw the way of the pipe."
        Exit Sub
    End If
    Keep id, f
    Part.ClearSelection2 True
End Sub

' A round bar along that way.
Sub Tube(ByVal id As String, ByVal way As String, ByVal diameter As Double, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim turn As Long
    Begin id
    If Not Drawn(way) Then
        Exit Sub
    End If
    For turn = 0 To 1
        Part.ClearSelection2 True
        SelectFeature way, False, 4
        Doing = "making the pipe"
        Set f = Part.FeatureManager.InsertProtrusionSwept4(False, False, 0, False, False, 0, 0, False, 0, 0, 0, 0, False, True, True, 0, True, True, diameter / 1000, turn)
        Set f = Made(f)
        If Not f Is Nothing Then
            Exit For
        End If
    Next turn
    If f Is Nothing Then
        Halt "SolidWorks did not make the pipe."
        Exit Sub
    End If
    keys = NewKeys("", "")
    If volume < 0 Then
        Finish id, f, keys, True, "", ""
    Else
        Finish id, f, keys, Fits(keys, volume, x, y, z, slack, reach), "", ""
    End If
End Sub

' ---------------------------------------------------------------- edges and faces

Sub Want(ByVal kind As String, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal a As Double, ByVal b As Double, ByVal c As Double)
    WantCount = WantCount + 1
    ReDim Preserve WantKind(WantCount)
    ReDim Preserve WantX(WantCount)
    ReDim Preserve WantY(WantCount)
    ReDim Preserve WantZ(WantCount)
    ReDim Preserve WantA(WantCount)
    ReDim Preserve WantB(WantCount)
    ReDim Preserve WantC(WantCount)
    WantKind(WantCount) = kind
    WantX(WantCount) = x / 1000
    WantY(WantCount) = y / 1000
    WantZ(WantCount) = z / 1000
    WantA(WantCount) = a
    WantB(WantCount) = b
    WantC(WantCount) = c
End Sub

' How well two directions agree: 1 for the same, -1 for opposite.
Function Agree(ByVal a As Double, ByVal b As Double, ByVal c As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double) As Double
    Dim size As Double
    Agree = 0
    size = Sqr((a * a + b * b + c * c) * (x * x + y * y + z * z))
    If size > 0 Then
        Agree = (a * x + b * y + c * z) / size
    End If
End Function

Function EdgeIs(ByVal e As Object, ByVal k As Long) As Boolean
    Dim p As Variant
    Dim d As Variant
    EdgeIs = False
    p = e.GetClosestPointOn(WantX(k), WantY(k), WantZ(k))
    If Abs(p(0) - WantX(k)) + Abs(p(1) - WantY(k)) + Abs(p(2) - WantZ(k)) < 0.000001 Then
        d = e.Evaluate2(p(3), 1)
        EdgeIs = Abs(Agree(d(3), d(4), d(5), WantA(k), WantB(k), WantC(k))) > 0.999999
    End If
End Function

Function FaceIs(ByVal f As Object, ByVal k As Long) As Boolean
    Dim p As Variant
    Dim n As Variant
    Dim s As Double
    FaceIs = False
    p = f.GetClosestPointOn(WantX(k), WantY(k), WantZ(k))
    If WantKind(k) = "point" Then
        FaceIs = Abs(p(0) - WantX(k)) + Abs(p(1) - WantY(k)) + Abs(p(2) - WantZ(k)) < 0.000001
        Exit Function
    End If
    ' A flat face in a plane, whether or not the point is inside it.
    n = f.Normal
    s = Agree(n(0), n(1), n(2), WantA(k), WantB(k), WantC(k))
    If WantKind(k) = "either" Then
        s = Abs(s)
    End If
    If s > 0.999999 Then
        FaceIs = Abs((p(0) - WantX(k)) * n(0) + (p(1) - WantY(k)) * n(1) + (p(2) - WantZ(k)) * n(2)) < 0.000001
    End If
End Function

Function SelectedCount(ByVal n As Long) As Long
    SelectedCount = Part.SelectionManager.GetSelectedObjectCount2(-1)
End Function

' Adds one edge or face to the selection, by whichever of the three documented ways works.
Sub SelectThing(ByVal thing As Object, ByVal kind As String, ByVal k As Long)
    Dim data As Object
    Dim one(0) As Object
    Dim given As Variant
    Dim ok As Boolean
    Dim n As Long
    Dim was As Long
    was = SelectedCount(0)
    On Error Resume Next
    Set data = Part.SelectionManager.CreateSelectData
    data.Mark = 1
    ok = thing.Select4(True, data)
    If SelectedCount(0) = was Then
        Set one(0) = thing
        given = one
        n = Part.Extension.MultiSelect2((given), True, data)
    End If
    If SelectedCount(0) = was Then
        ok = Part.Extension.SelectByID2("", kind, WantX(k), WantY(k), WantZ(k), True, 1, Nothing, 0)
    End If
End Sub

' Selects every wanted edge or face of the body of "target". False when one of them is not there.
Function SelectWanted(ByVal target As String, ByVal kind As String) As Boolean
    Dim found() As Object
    Dim things As Variant
    Dim taken() As Boolean
    Dim here As Boolean
    Dim hit As Boolean
    Dim b As Long
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Doing = "selecting edges or faces"
    SelectWanted = True
    Part.ClearSelection2 True
    n = BodiesOf(target, "", found)
    If n = 0 Then
        SelectWanted = False
        Exit Function
    End If
    If kind = "EDGE" Then
        things = found(1).GetEdges
    Else
        things = found(1).GetFaces
    End If
    ReDim taken(UBound(things))
    For k = 1 To WantCount
        hit = False
        For j = LBound(things) To UBound(things)
            If kind = "EDGE" Then
                here = EdgeIs(things(j), k)
            Else
                here = FaceIs(things(j), k)
            End If
            If here Then
                hit = True
                If Not taken(j) Then
                    taken(j) = True
                    b = SelectedCount(0)
                    SelectThing things(j), kind, k
                    If SelectedCount(0) = b Then
                        hit = False
                    End If
                End If
            End If
        Next j
        If Not hit Then
            Tell "missing " & kind & " at " & WantX(k) * 1000 & " " & WantY(k) * 1000 & " " & WantZ(k) * 1000
            SelectWanted = False
        End If
    Next k
End Function

' A rounding, bevel or shell that did not work leaves a part that is still worth having, so the rest goes on.
Sub Skip(ByVal id As String, ByVal target As String, ByVal what As String)
    Part.ClearSelection2 True
    SameBodies id, target
    WantCount = 0
    Skipped = True
    Note "SolidWorks did not make the " & what & " """ & id & """. Add it by hand; the steps after it were made without it."
End Sub

' "what" is fillet, chamfer or shell. Chamfers have three spellings, tried until one gives the right volume.
Sub Dress(ByVal id As String, ByVal what As String, ByVal target As String, ByVal size As Double, ByVal expr As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim zero As Variant
    Dim kind As String
    Dim turn As Long
    Dim last As Long
    Dim d As Double
    Dim good As Boolean
    Begin id
    If Not Ready(target) Then
        WantCount = 0
        Exit Sub
    End If
    d = size / 1000
    zero = 0
    kind = "EDGE"
    last = 1
    If what = "shell" Then
        kind = "FACE"
        last = 2
    End If
    If what = "chamfer" Then
        last = 3
    End If
    For turn = 1 To last
        If Not SelectWanted(target, kind) Then
            Skip id, target, what
            Exit Sub
        End If
        Set f = Nothing
        If what = "fillet" Then
            Set f = Part.FeatureManager.FeatureFillet3(195, d, 0, 0, 0, 0, 0, zero, zero, zero, zero, zero, zero, zero)
        ElseIf what = "shell" Then
            Part.InsertFeatureShell d, turn = 2
        ElseIf turn = 1 Then
            Set f = Part.FeatureManager.InsertFeatureChamfer(4, 2, d, 0, d, d, d, 0)
        ElseIf turn = 2 Then
            Set f = Part.FeatureManager.InsertFeatureChamfer(4, 16, d, 0, d, d, d, 0)
        Else
            Set f = Part.FeatureManager.InsertFeatureChamfer(4, 1, d, Atn(1), 0, 0, 0, 0)
        End If
        Set f = Made(f)
        good = False
        If Not f Is Nothing Then
            keys = NewKeys(target, "")
            good = Fits(keys, volume, x, y, z, slack, reach)
            If good Or turn = last Then
                Exit For
            End If
            Remove f
        End If
    Next turn
    If f Is Nothing Then
        Skip id, target, what
        Exit Sub
    End If
    WantCount = 0
    Finish id, f, keys, good, target, ""
    Drive f, d, expr, True
End Sub

' ---------------------------------------------------------------- sweeps and lofts

Sub Sweep(ByVal id As String, ByVal profile As String, ByVal path As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Begin id
    If Not Drawn(profile) Or Not Drawn(path) Then
        Exit Sub
    End If
    Part.ClearSelection2 True
    SelectFeature profile, False, 1
    SelectFeature path, True, 4
    Set f = Part.FeatureManager.InsertProtrusionSwept4(False, False, 0, False, False, 0, 0, False, 0, 0, 0, 0, False, True, True, 0, True, False, 0, 0)
    Set f = Made(f)
    If f Is Nothing Then
        Halt "SolidWorks did not make the sweep."
        Exit Sub
    End If
    keys = NewKeys("", "")
    Finish id, f, keys, Fits(keys, volume, x, y, z, slack, reach), "", ""
End Sub

' One outline of a loft, picked at its first corner so that the outlines line up. The point is in millimetres.
Sub Through(ByVal profile As String, ByVal x As Double, ByVal y As Double, ByVal z As Double)
    If Not Drawn(profile) Then
        Exit Sub
    End If
    PickCount = PickCount + 1
    ReDim Preserve PickNames(PickCount)
    ReDim Preserve PickAt(6 * PickCount + 5)
    PickNames(PickCount) = profile
    PickAt(6 * PickCount) = x
    PickAt(6 * PickCount + 1) = y
    PickAt(6 * PickCount + 2) = z
End Sub

' For a loft between two outlines of an arc, a side, an arc and a side, where a side of one is very short: another place to
' pick the outline just named, on its first arc and nearer to the first corner than to any other. Then the plane of the
' outline, its four corners, and a point on each arc. LoftInPieces makes the same shape out of these.
Sub Spare(ByVal plane As String, ByVal offset As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal u1 As Double, ByVal v1 As Double, ByVal u2 As Double, ByVal v2 As Double, ByVal u3 As Double, ByVal v3 As Double, ByVal u4 As Double, ByVal v4 As Double, ByVal ua As Double, ByVal va As Double, ByVal ub As Double, ByVal vb As Double)
    If Halted Then
        Exit Sub
    End If
    PickAt(6 * PickCount + 3) = x
    PickAt(6 * PickCount + 4) = y
    PickAt(6 * PickCount + 5) = z
    SpareCount = SpareCount + 1
    ReDim Preserve SpareAt(13 * SpareCount + 12)
    SparePlane = plane
    SpareAt(13 * SpareCount) = offset
    SpareAt(13 * SpareCount + 1) = u1
    SpareAt(13 * SpareCount + 2) = v1
    SpareAt(13 * SpareCount + 3) = u2
    SpareAt(13 * SpareCount + 4) = v2
    SpareAt(13 * SpareCount + 5) = u3
    SpareAt(13 * SpareCount + 6) = v3
    SpareAt(13 * SpareCount + 7) = u4
    SpareAt(13 * SpareCount + 8) = v4
    SpareAt(13 * SpareCount + 9) = ua
    SpareAt(13 * SpareCount + 10) = va
    SpareAt(13 * SpareCount + 11) = ub
    SpareAt(13 * SpareCount + 12) = vb
End Sub

Sub BeginLoft(ByVal id As String)
    Begin id
    PickCount = 0
    SpareCount = 0
    Part.ClearSelection2 True
End Sub

' One try at a loft. The first way picks the outlines at their first corners, the second beside them, and the third as a
' whole. The fourth does not keep the walls smooth where the outlines are, and the fifth draws them as splines.
Function RawLoft(ByVal way As Long) As Object
    Dim f As Object
    Dim at As Long
    Dim k As Long
    Dim was As Long
    Dim ok As Boolean
    Part.ClearSelection2 True
    For k = 1 To PickCount
        was = SelectedCount(0)
        If way <> 3 Then
            at = 6 * k
            If way > 1 And SpareCount > 0 Then
                at = at + 3
            End If
            ok = Part.Extension.SelectByID2(Features(FeatureIndex(PickNames(k))).Name, "SKETCH", PickAt(at) / 1000, PickAt(at + 1) / 1000, PickAt(at + 2) / 1000, True, 1, Nothing, 0)
        End If
        If SelectedCount(0) = was Then
            SelectFeature PickNames(k), True, 1
        End If
    Next k
    Set f = Part.FeatureManager.InsertProtrusionBlend2(False, way <> 4, way = 5, 1, 0, 0, 1, 1, True, True, False, 0, 0, 0, False, True, True, 0)
    Set RawLoft = Made(f)
End Function

Sub Loft(ByVal id As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim f As Object
    Dim keys As Variant
    Dim way As Long
    Dim turn As Long
    Dim best As Long
    Dim bestOff As Double
    Dim good As Boolean
    If Halted Then
        Exit Sub
    End If
    Reasons ""
    best = 0
    For turn = 1 To 5
        way = turn
        ' SolidWorks 2027 makes a loft to a much smaller outline in way 4, and called the first three self-intersecting.
        If SpareCount > 0 And turn <= 4 Then
            way = turn - 1
            If turn = 1 Then
                way = 4
            End If
        End If
        Doing = "making the loft"
        Set f = Nothing
        If way <> 2 Or SpareCount > 0 Then
            Set f = RawLoft(way)
            If f Is Nothing Then
                Reasons "loft, way " & way
            End If
        End If
        If Not f Is Nothing Then
            keys = NewKeys("", "")
            good = True
            If volume > 0 Then
                good = Fits(keys, volume, x, y, z, slack, reach)
            End If
            If good Then
                If way > 1 Or turn > 1 Then
                    Tell "the loft is made in way " & way
                End If
                Finish id, f, keys, True, "", ""
                Exit Sub
            End If
            If best = 0 Or LastOff + FarOff < bestOff Then
                best = way
                bestOff = LastOff + FarOff
            End If
            Remove f
        End If
    Next turn
    If SpareCount = 2 Then
        LoftInPieces id, volume, x, y, z, slack, reach
    ElseIf best > 0 Then
        Set f = RawLoft(best)
        If f Is Nothing Then
            Halt "SolidWorks did not make the loft again."
            Exit Sub
        End If
        keys = NewKeys("", "")
        Finish id, f, keys, Fits(keys, volume, x, y, z, slack, reach), "", ""
    Else
        Halt "SolidWorks did not make the loft."
    End If
End Sub

' The same shape as three lofts and a Combine: each end with its arc, and the block with flat sides between them.
Sub LoftInPieces(ByVal id As String, ByVal volume As Double, ByVal x As Double, ByVal y As Double, ByVal z As Double, ByVal slack As Double, ByVal reach As Double)
    Dim at() As Double
    Dim plane As String
    Dim name As String
    Dim outline As String
    Dim p As Variant
    Dim piece As Long
    Dim turn As Long
    Dim b As Long
    Dim way As Long
    Dim first1 As Long
    Dim f As Object
    Dim keys As Variant
    ' A copy, because the lofts of the pieces start afresh.
    ReDim at(UBound(SpareAt))
    For b = 1 To UBound(SpareAt)
        at(b) = SpareAt(b)
    Next b
    plane = SparePlane
    Tell "the loft " & id & " is made in three pieces"
    For piece = 1 To 3
        name = id & "_" & piece
        For turn = 1 To 2
            b = 13 * turn
            outline = name & "_outline" & turn
            SketchOn outline, plane, at(b), outline & "_plane", ""
            If piece < 3 Then
                Corner at(b + 4 * piece - 3), at(b + 4 * piece - 2)
                Corner at(b + 4 * piece - 1), at(b + 4 * piece)
                ArcSide 1, at(b + 2 * piece + 7), at(b + 2 * piece + 8), 2
                LineSide 2, 1
            Else
                Corner at(b + 1), at(b + 2)
                Corner at(b + 3), at(b + 4)
                Corner at(b + 5), at(b + 6)
                Corner at(b + 7), at(b + 8)
                LineSide 1, 2
                LineSide 2, 3
                LineSide 3, 4
                LineSide 4, 1
            End If
            JoinCorners 0
            FixSketch 0
            EndSketch 0
        Next turn
        If Halted Then
            Exit Sub
        End If
        BeginLoft name
        For turn = 1 To 2
            b = 13 * turn
            SketchPlane = plane
            first1 = 0
            If piece = 2 Then
                first1 = 4
            End If
            p = World(at(b + 1 + first1), at(b + 2 + first1), at(b))
            Through name & "_outline" & turn, p(0) * 1000, p(1) * 1000, p(2) * 1000
        Next turn
        Set f = Nothing
        For way = 1 To 5
            If f Is Nothing And way <> 2 Then
                Set f = RawLoft(way)
            End If
        Next way
        If f Is Nothing Then
            Reasons "piece " & piece
            Halt "SolidWorks did not make the loft, and not in three pieces either."
            Exit Sub
        End If
        keys = NewKeys("", "")
        Finish name, f, keys, True, "", ""
    Next piece
    GroupBodies id & "_rest", id & "_2|" & id & "_3"
    Combine id, 15903, id & "_1", id & "_rest", volume, x, y, z, slack, reach
End Sub

' What SolidWorks itself has said since the last time it was asked.
Sub Reasons(ByVal about As String)
    Dim texts As Variant
    Dim numbers As Variant
    Dim kinds As Variant
    Dim n As Long
    Dim k As Long
    On Error Resume Next
    n = App.GetErrorMessages(texts, numbers, kinds)
    If about <> "" Then
        Telling = True
        Tell "refused: " & about
        If IsArray(texts) Then
            For k = LBound(texts) To UBound(texts)
                Tell "SolidWorks said: " & Replace(Replace(texts(k), vbCr, " "), vbLf, " ")
            Next k
        End If
    End If
End Sub

' ---------------------------------------------------------------- sizes that follow each other

Sub AddLink(ByVal name As String, ByVal expr As String, ByVal was As Double)
    LinkCount = LinkCount + 1
    ReDim Preserve LinkNames(LinkCount)
    ReDim Preserve LinkTexts(LinkCount)
    ReDim Preserve LinkWas(LinkCount)
    LinkNames(LinkCount) = name
    LinkTexts(LinkCount) = expr
    LinkWas(LinkCount) = was
End Sub

' Finds the size of a feature that now has the value "reads", to be tied to a formula when all the steps are there.
Sub Drive(ByVal f As Object, ByVal reads As Double, ByVal expr As String, ByVal every As Boolean)
    Dim shown As Object
    Dim d As Object
    Dim hit As Boolean
    Doing = "looking for a size to link"
    If Halted Or expr = "" Then
        Exit Sub
    End If
    hit = False
    Set shown = f.GetFirstDisplayDimension
    Do While Not shown Is Nothing
        Set d = DimensionOf(shown)
        If Not d Is Nothing Then
            If every Or Not hit Then
                If Abs(d.SystemValue - reads) <= 0.000000001 + 0.000000001 * Abs(reads) Then
                    If InStr(d.FullName & "@", "@" & f.Name & "@") > 0 Then
                        If Not Linked(d.Name & "@" & f.Name) Then
                            AddLink d.Name & "@" & f.Name, expr, d.SystemValue
                            hit = True
                        End If
                    End If
                End If
            End If
        End If
        Set shown = f.GetNextDisplayDimension(shown)
    Loop
    If Not hit Then
        Tell "no size of " & f.Name & " reads " & reads
    End If
End Sub

Function Linked(ByVal name As String) As Boolean
    Dim k As Long
    Linked = False
    For k = 1 To LinkCount
        If LinkNames(k) = name Then
            Linked = True
        End If
    Next k
End Function

' One equation. False when SolidWorks did not take it.
Function Equation(ByVal name As String, ByVal expr As String) As Boolean
    Dim list As Object
    Dim n As Long
    Doing = "adding an equation"
    Set list = Part.GetEquationMgr
    n = list.GetCount
    n = list.Add2(-1, """" & name & """ = " & expr, False)
    Equation = n >= 0
    If n < 0 Then
        Tell "equation refused: " & name & " = " & expr
    End If
End Function

' A named size of the design, such as "wall", in Tools > Equations.
Sub NamedSize(ByVal name As String, ByVal expr As String)
    If Halted Then
        Exit Sub
    End If
    StepName = name
    If Not Equation(name, expr) Then
        Note "The size """ & name & """ was not added to the equations."
    End If
End Sub

' Ties the sizes of the steps to the named sizes, rebuilds, and undoes it all if that changed the part.
Sub LinkSizes(ByVal final As String, ByVal named As Long)
    Dim list As Object
    Dim found() As Object
    Dim k As Long
    Dim n As Long
    Dim refused As Long
    Dim ok As Boolean
    Dim now1 As Double
    Dim culprit As String
    Doing = "linking the sizes"
    If Halted Or named = 0 Then
        Exit Sub
    End If
    StepName = "equations"
    refused = 0
    For k = 1 To LinkCount
        If Not Equation(LinkNames(k), LinkTexts(k)) Then
            refused = refused + 1
        End If
    Next k
    Set list = Part.GetEquationMgr
    n = list.EvaluateAll
    ok = Part.ForceRebuild3(False)
    culprit = ""
    For k = 1 To LinkCount
        now1 = Part.Parameter(LinkNames(k)).SystemValue
        If Abs(now1 - LinkWas(k)) > 0.00000001 + 0.00000001 * Abs(LinkWas(k)) Then
            Tell "equation moved " & LinkNames(k) & " = " & LinkTexts(k) & " from " & LinkWas(k) & " to " & now1
            If culprit = "" Then
                culprit = " The first size that moved is " & LinkNames(k) & "."
            End If
        End If
    Next k
    If BodiesOf(final, "", found) = 0 Then
        For k = list.GetCount - 1 To 0 Step -1
            n = list.Delete(k)
        Next k
        For k = 1 To LinkCount
            Part.Parameter(LinkNames(k)).SystemValue = LinkWas(k)
        Next k
        ok = Part.ForceRebuild3(False)
        Note "The equations changed the part, so they were taken out. The steps are right, but their sizes do not follow each other." & culprit
    ElseIf refused > 0 Then
        Note refused & " sizes do not follow the named sizes, because SolidWorks refused their equations."
    End If
End Sub

' ---------------------------------------------------------------- the end

' What SolidWorks says is wrong with the steps, for whoever has to find out why one shows a warning.
Sub ListWarnings(ByVal n As Long)
    Dim k As Long
    Dim code As Long
    Dim warn As Boolean
    Dim state As Long
    On Error Resume Next
    For k = 1 To FeatureCount
        code = 0
        code = Features(k).GetErrorCode2(warn)
        If code <> 0 Then
            WarnCount = WarnCount + 1
            Tell "SolidWorks says " & code & " about " & FeatureNames(k) & " (" & Features(k).GetTypeName2 & "), only a warning: " & warn
        End If
        If Features(k).GetTypeName2 = "ProfileFeature" Then
            state = 3
            state = Features(k).GetSpecificFeature2.GetConstrainedStatus
            If state > 3 Then
                Tell "the sketch " & FeatureNames(k) & " has state " & state
            End If
        End If
    Next k
End Sub

Sub HideHelpers(ByVal n As Long)
    Dim k As Long
    Dim ok As Boolean
    Dim kind As String
    On Error Resume Next
    For k = 1 To FeatureCount
        kind = Features(k).GetTypeName2
        If kind = "RefPlane" Or kind = "RefAxis" Then
            ok = Features(k).Select2(False, 0)
            Part.BlankRefGeom
        End If
    Next k
    Part.ClearSelection2 True
    Part.ShowNamedView2 "", 7
    Part.ViewZoomtofit2
End Sub

' What happened, beside the macro, for whoever has to find out why a step differs.
Sub WriteTrace(ByVal n As Long)
    Dim path As String
    On Error Resume Next
    path = App.GetCurrentMacroPathName
    If path <> "" Then
        Open path & ".txt" For Output As #1
        Print #1, "SolidWorks " & App.RevisionNumber
        Print #1, Trace
        Close #1
    End If
End Sub

Sub Report(ByVal title As String, ByVal final As String)
    Dim text As String
    Dim found() As Object
    Dim n As Long
    Restore 0
    If Not Part Is Nothing Then
        ListWarnings 0
        HideHelpers 0
    End If
    If Not Halted Then
        Settle 0
        n = UBound(AllKeys(0))
        If n > 1 Then
            Note "The part holds " & n & " bodies, because the design leaves some unused. The finished one is """ & final & """."
        End If
    End If
    text = title & ": " & StepsDone & " of " & StepCount & " steps rebuilt in SolidWorks."
    If NoteCount = 0 Then
        text = text & vbCrLf & vbCrLf & "Every step has the volume and the place that it has in Mirum. Save the part to keep it."
    Else
        text = text & vbCrLf & Notes
    End If
    Tell text
    WriteTrace 0
    If Len(text) > 1000 Then
        text = Left(text, 990) & " ..."
    End If
    MsgBox text
End Sub

Sub Broke(ByVal why As String)
    Halt why & " (while " & Doing & ")"
End Sub
